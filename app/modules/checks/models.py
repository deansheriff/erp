"""Checks (ADR 0043): the settings, the warnings found, and the records each is about."""

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin

Money = Numeric(14, 2)
SEVERITIES = ("high", "normal")
STATUSES = ("open", "fine", "problem", "gone")


class CheckSettings(Base):
    """One row (id 1). Off until someone allowed to turns checks on. Every number is to
    confirm."""

    __tablename__ = "check_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="one_row"),
        CheckConstraint("bill_days BETWEEN 1 AND 365", name="bill_days"),
        CheckConstraint("bank_days BETWEEN 1 AND 365", name="bank_days"),
        CheckConstraint("round_from > 0 AND round_step > 0", name="round"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    since: Mapped[datetime | None]  # only records made from then on are checked
    bill_on: Mapped[bool] = mapped_column(Boolean, server_default="true")
    bill_days: Mapped[int] = mapped_column(SmallInteger, server_default="30")
    bank_on: Mapped[bool] = mapped_column(Boolean, server_default="true")
    bank_days: Mapped[int] = mapped_column(SmallInteger, server_default="14")
    round_on: Mapped[bool] = mapped_column(Boolean, server_default="true")
    round_from: Mapped[Decimal] = mapped_column(Money, server_default="20000")
    round_step: Mapped[Decimal] = mapped_column(Money, server_default="5000")
    repeat_on: Mapped[bool] = mapped_column(Boolean, server_default="true")
    hours_on: Mapped[bool] = mapped_column(Boolean, server_default="true")
    hours_from: Mapped[time] = mapped_column(Time, server_default="22:00")
    hours_to: Mapped[time] = mapped_column(Time, server_default="06:00")
    # 20b: the forecasts' checks. Their figures are the forecasts module's own.
    stock_on: Mapped[bool] = mapped_column(Boolean, server_default="true")
    cash_on: Mapped[bool] = mapped_column(Boolean, server_default="true")
    late_on: Mapped[bool] = mapped_column(Boolean, server_default="true")
    limit_on: Mapped[bool] = mapped_column(Boolean, server_default="true")
    over_on: Mapped[bool] = mapped_column(Boolean, server_default="true")
    finish_on: Mapped[bool] = mapped_column(Boolean, server_default="true")
    message_at: Mapped[time] = mapped_column(Time, server_default="08:00")
    message_on: Mapped[date | None]  # the last day the morning message was handled


class Warning(IdMixin, Base):
    """One thing a check found. `key` names the check and the record, so it's made once;
    `signature` is what it was about, so a decided one returns only if that changes."""

    __tablename__ = "check_warnings"
    __table_args__ = (
        CheckConstraint("severity IN ('high', 'normal')", name="severity"),
        CheckConstraint("status IN ('open', 'fine', 'problem', 'gone')", name="status"),
        Index("ix_check_warnings_status_found_at", "status", "found_at"),
    )

    key: Mapped[str] = mapped_column(String(80), unique=True)
    signature: Mapped[str] = mapped_column(String(64))
    check: Mapped[str] = mapped_column(String(10))
    severity: Mapped[str] = mapped_column(String(6))
    status: Mapped[str] = mapped_column(String(8), server_default="open")
    subject: Mapped[str] = mapped_column(String(200))  # the record, for the list
    reason: Mapped[str] = mapped_column(Text)
    amount: Mapped[Decimal | None] = mapped_column(Money)
    facts: Mapped[list[list[str]]] = mapped_column(JSONB, server_default="[]")  # label, value
    # What Explain may send: no people's names, bank details or receipts.
    brief: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    # Whose entry it's about, as user ids: they can't decide it.
    involved: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    # Whose to decide, for a project: its manager's account.
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    record_at: Mapped[datetime]  # when the record it's about was made
    found_at: Mapped[datetime] = mapped_column(server_default=func.now())
    told_at: Mapped[datetime | None]  # sent at once, or in a morning message
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]
    note: Mapped[str | None] = mapped_column(Text)
    explanation: Mapped[str | None] = mapped_column(Text)
    explained_at: Mapped[datetime | None]

    @property
    def about(self) -> dict[str, Any]:
        return {"check": self.check, "subject": self.subject, "severity": self.severity}


class WarningRecord(IdMixin, Base):
    """A record a warning is about, so the record's own page can show the warning."""

    __tablename__ = "check_warning_records"
    __table_args__ = (Index("ix_check_warning_records_entity", "entity_type", "entity_id"),)

    warning_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("check_warnings.id", ondelete="CASCADE"), index=True
    )
    entity_type: Mapped[str] = mapped_column(String(12))
    entity_id: Mapped[uuid.UUID]
    label: Mapped[str] = mapped_column(String(300))
    position: Mapped[int] = mapped_column(SmallInteger, server_default="0")
