"""Queue texts and hand them to a provider (ADR 0037). The provider is chosen later;
meanwhile `ConsoleSender` logs each text (number and purpose, never the body) and marks
it logged, so nothing is lost and the outbox shows what would have gone."""

import logging
import re
from collections.abc import Sequence
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.db import session_scope
from app.core.errors import ValidationFailed
from app.sms.models import SmsOutbox

log = logging.getLogger(__name__)
MAX_LENGTH = 459  # three SMS segments
_LOCAL = re.compile(r"^0[789][01]\d{8}$")
_INTERNATIONAL = re.compile(r"^\+?234[789][01]\d{8}$")


def normalise(number: str) -> str | None:
    """A Nigerian mobile number as +234…, or None if it isn't one."""
    digits = re.sub(r"[\s\-().]", "", number)
    if _LOCAL.match(digits):
        return "+234" + digits[1:]
    if _INTERNATIONAL.match(digits):
        return "+" + digits.lstrip("+")
    return None


def queue(
    db: Session, *, to: str, body: str, purpose: str, reference: str | None = None
) -> SmsOutbox:
    """Add a text to the outbox in the caller's transaction."""
    number = normalise(to)
    if number is None:
        raise ValidationFailed(
            field_errors={"phone": "Enter a Nigerian mobile number, like 0803 123 4567."}
        )
    row = SmsOutbox(to_number=number, body=body[:MAX_LENGTH], purpose=purpose, reference=reference)
    db.add(row)
    db.flush()
    return row


class Sender(Protocol):
    def send(self, to: str, body: str) -> str:
        """Send a text. Returns the status it ends in: sent or logged."""
        ...


class ConsoleSender:
    """No provider yet: log that a text would go, and keep it as logged."""

    def send(self, to: str, body: str) -> str:
        log.info("sms_logged", extra={"to": to[:7] + "…", "length": len(body)})
        return "logged"


def sender() -> Sender:
    return ConsoleSender()


def send_pending(limit: int = 100) -> int:
    """Hand queued texts to the provider. Returns how many were handled."""
    with session_scope() as db:
        return send_queued(db, limit=limit)


def send_queued(db: Session, *, limit: int = 100) -> int:
    rows = db.scalars(
        select(SmsOutbox)
        .where(SmsOutbox.status == "queued")
        .order_by(SmsOutbox.created_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    out = sender()
    for row in rows:
        row.attempts += 1
        try:
            row.status = out.send(row.to_number, row.body)
        except Exception:  # noqa: BLE001  (a provider failure is recorded, not raised)
            row.status, row.last_error = "failed", "provider_error"
        row.handled_at = clock.now()
    db.flush()
    return len(rows)


def recent(db: Session, *, limit: int = 20) -> Sequence[SmsOutbox]:
    return db.scalars(select(SmsOutbox).order_by(SmsOutbox.created_at.desc()).limit(limit)).all()
