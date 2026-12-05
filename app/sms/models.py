"""The SMS outbox (ADR 0037): texts are queued in the caller's transaction and a worker
hands them to the provider. Until a provider is chosen, the worker only logs them."""

from datetime import datetime

from sqlalchemy import CheckConstraint, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin

SMS_STATUSES = ("queued", "logged", "sent", "failed")


class SmsOutbox(IdMixin, Base):
    __tablename__ = "sms_outbox"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'logged', 'sent', 'failed')", name="status"),
        Index("ix_sms_outbox_status", "status"),
    )

    to_number: Mapped[str] = mapped_column(String(20))  # +234…
    body: Mapped[str] = mapped_column(Text)
    purpose: Mapped[str] = mapped_column(String(40))  # e.g. pos_receipt
    reference: Mapped[str | None] = mapped_column(String(60))  # e.g. POS-000142
    status: Mapped[str] = mapped_column(String(8), server_default="queued")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    handled_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(String(40))  # a category, never raw text
