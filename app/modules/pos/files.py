"""File purposes for the point of sale: the transfer receipt a customer sent the
restaurant chat bot, kept with the bot order (ADR 0038, 16c). The bot's service account
attaches it; cashiers see it in the till's Incoming queue once it's scanned."""

import uuid
from datetime import timedelta

from sqlalchemy.orm import Session

from app.authz.engine import Resource
from app.files.purposes import MB, FilePurpose
from app.modules.pos.models import BotOrder


def _bot_order(db: Session, entity_id: str) -> Resource | None:
    try:
        row = db.get(BotOrder, uuid.UUID(entity_id))
    except ValueError:
        return None
    return Resource() if row else None


TRANSFER_RECEIPT = FilePurpose(
    key="pos_transfer_receipt",
    label="Transfer receipt",
    entity_type="pos_bot_order",
    allowed_types=frozenset({"application/pdf", "image/png", "image/jpeg", "image/webp"}),
    max_bytes=10 * MB,
    attach_permission="pos.api.order",
    view_permission="pos.sale.create",
    # Kept six years, like other financial records (confirm).
    retention=timedelta(days=6 * 365),
    inline=True,
    classification="directory",
    resolve=_bot_order,
)

PURPOSES = (TRANSFER_RECEIPT,)
