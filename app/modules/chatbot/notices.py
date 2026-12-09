"""Telling customers in Chatwoot when a cashier accepts or rejects their order (ADR 0038,
16c). The notice is written in the cashier's transaction, so it exists only if the
decision does, and a worker sends it (every minute, and soon after the decision)."""

import logging
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import Conflict
from app.modules.chatbot import chatwoot, common, pipeline
from app.modules.chatbot.models import ChatbotNotice
from app.modules.pos import service as pos

MAX_ATTEMPTS = 5
_REF = re.compile(r"^chatwoot-(\d+)-\d+$")
log = logging.getLogger(__name__)


def order_decided(db: Session, decision: pos.BotOrderDecision) -> None:
    """Called by the POS when a cashier decides a bot order (wired in app/wiring.py)."""
    found = _REF.match(decision.client_ref)
    if found is None or decision.status not in ("accepted", "rejected"):
        return  # not an order this chat bot took
    row = common.settings(db)
    if decision.status == "accepted":
        body = row.accepted_message.replace("{number}", decision.number)
    else:
        body = row.rejected_message.replace("{number}", decision.number).replace(
            "{reason}", decision.reason or "the restaurant couldn't take it"
        )
    db.add(ChatbotNotice(conversation_id=int(found.group(1)), body=body[:1000]))
    db.flush()
    _kick()


def _kick() -> None:
    """Ask a worker to send soon. Best effort: the beat schedule sends them anyway."""
    try:
        from app.modules.chatbot import tasks  # noqa: PLC0415  (Celery only when it's needed)

        tasks.send_notices.apply_async(countdown=5, retry=False)
    except Exception:  # noqa: BLE001  (a missing broker only delays the message)
        log.info("chatbot.notice_deferred")


def send_pending(db: Session, limit: int = 50) -> int:
    """Send waiting notices; a failure is retried up to five times. Returns how many sent."""
    rows = list(
        db.scalars(
            select(ChatbotNotice)
            .where(ChatbotNotice.status == "pending")
            .order_by(ChatbotNotice.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )
    if not rows:
        return 0
    try:
        client = pipeline.bot_client(db)
    except Conflict:
        return 0  # not connected: they wait
    sent = 0
    with client:
        for row in rows:
            row.attempts += 1
            try:
                client.send_message(row.conversation_id, row.body)
            except chatwoot.ChatwootError:
                if row.attempts >= MAX_ATTEMPTS:
                    row.status = "failed"
                continue
            row.status, row.sent_at = "sent", clock.now()
            pipeline.keep_message(
                db, row.conversation_id, None, "outgoing", "agent_bot", False, row.body
            )
            sent += 1
    db.flush()
    return sent
