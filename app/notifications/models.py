"""Notifications (ADR 0036): one row per person per event, shown in the inbox on the web
and in the app, and pushed to their phones unless quiet hours hold it. A notification
says who and what, never the content of a message."""

import uuid
from datetime import datetime, time

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, String, Time, false, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin

KINDS = (
    "message",  # a direct message or a mention
    "approval",  # something waiting for this person's decision
    "decision",  # a decision on this person's own request
    "announcement",
    "reminder",
)
PUSH_STATES = ("pending", "sent", "held", "none", "failed")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Notification(IdMixin, Base):
    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(_in("kind", KINDS), name="kind"),
        CheckConstraint(_in("push_state", PUSH_STATES), name="push_state"),
        Index("ix_notifications_user_created", "user_id", "created_at"),
        Index("ix_notifications_push_pending", "push_state"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(12))
    # Who and what ("New message from Amaka Okafor"); never a message's text.
    title: Mapped[str] = mapped_column(String(200))
    # Context, such as the conversation's name or the request's dates.
    context: Mapped[str | None] = mapped_column(String(200))
    # Where it leads in the app and on the web, as a path ("/leave/approvals").
    link: Mapped[str | None] = mapped_column(String(300))
    entity_type: Mapped[str | None] = mapped_column(String(40))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    read_at: Mapped[datetime | None]
    push_state: Mapped[str] = mapped_column(String(8), server_default="pending")
    pushed_at: Mapped[datetime | None]


class NotificationPreference(Base):
    """Per person; quiet hours are off by default."""

    __tablename__ = "notification_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    quiet_enabled: Mapped[bool] = mapped_column(Boolean, server_default=false())
    quiet_start: Mapped[time | None] = mapped_column(Time)
    quiet_end: Mapped[time | None] = mapped_column(Time)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
