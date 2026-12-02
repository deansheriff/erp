"""Announcements (ADR 0036): the post, who it was sent to (fixed when it's posted), when
each person read and acknowledged it, and its attachments."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin

AUDIENCES = ("everyone", "chosen")
TITLE_LIMIT = 200
BODY_LIMIT = 10000


class Announcement(IdMixin, Base):
    __tablename__ = "announcements"
    __table_args__ = (
        CheckConstraint("audience IN ('everyone', 'chosen')", name="audience"),
        Index("ix_announcements_posted_at", "posted_at"),
    )

    title: Mapped[str] = mapped_column(String(TITLE_LIMIT))
    body: Mapped[str] = mapped_column(Text)
    audience: Mapped[str] = mapped_column(String(8))
    # For a chosen audience: the departments and branches it went to.
    department_ids: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")
    branch_ids: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")
    requires_ack: Mapped[bool] = mapped_column(Boolean, server_default=false())
    posted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    posted_at: Mapped[datetime] = mapped_column(server_default=func.now())
    withdrawn_at: Mapped[datetime | None]


class AnnouncementRecipient(Base):
    __tablename__ = "announcement_recipients"
    __table_args__ = (Index("ix_announcement_recipients_user", "user_id"),)

    announcement_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("announcements.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    read_at: Mapped[datetime | None]
    acknowledged_at: Mapped[datetime | None]


class AnnouncementAttachment(IdMixin, Base):
    __tablename__ = "announcement_attachments"
    __table_args__ = (Index("ix_announcement_attachments_announcement", "announcement_id"),)

    announcement_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("announcements.id", ondelete="CASCADE")
    )
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("files.id"))
    name: Mapped[str] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
