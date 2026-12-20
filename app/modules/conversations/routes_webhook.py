"""Chatwoot's account webhook for Customer conversations (ADR 0042):
`POST /webhooks/chatwoot/conversations/{key}`, public. The secret key in the address is
the check; the body only says which chat changed, and the ERP then reads that chat from
Chatwoot itself. It answers 200 at once and copies in the background."""

import json
import logging
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.authz.declarations import public
from app.core import clock
from app.core.db import session_scope
from app.modules.conversations import common, setup, sync

router = APIRouter(include_in_schema=False)
log = logging.getLogger(__name__)
MAX_BODY_BYTES = 1_000_000


async def raw_body(request: Request) -> bytes:
    if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
        return b""
    return await request.body()


RawBody = Annotated[bytes, Depends(raw_body)]


def _queue(action: str, chatwoot_id: int | None) -> None:
    from app.modules.conversations import tasks  # noqa: PLC0415  (Celery only when needed)

    if action == "refresh" and chatwoot_id:
        tasks.refresh_chat.apply_async((chatwoot_id,), retry=False)
    elif action == "sync":
        tasks.sync_all.apply_async((), retry=False)


# Tests run the work inline instead of through the broker.
dispatch: Callable[[str, int | None], None] = _queue


@router.post("/webhooks/chatwoot/conversations/{key}")
@public
def conversations_webhook(key: str, body: RawBody) -> JSONResponse:
    if len(key) > 100:
        return JSONResponse({"ok": False}, status_code=404)
    with session_scope() as db:
        if not setup.webhook_key_matches(db, key):
            log.warning("conversations.webhook_rejected")
            return JSONResponse({"ok": False}, status_code=404)
        common.settings(db).last_webhook_at = clock.now()
    if not body:  # empty, or over the size limit
        return JSONResponse({"ok": False}, status_code=400)
    try:
        payload = json.loads(body)
    except ValueError:
        return JSONResponse({"ok": False}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"ok": False}, status_code=400)
    with session_scope() as db:
        target = sync.webhook_target(db, payload)
    if target is not None:
        try:
            dispatch("refresh", target)
        except Exception:  # a missing broker mustn't fail Chatwoot's delivery
            log.exception("conversations.queue_failed", extra={"conversation_id": target})
    return JSONResponse({"ok": True})
