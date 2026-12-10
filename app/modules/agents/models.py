"""The AI workforce (ADR 0041), stage 18a: the limits, agents (a service account with a
role and instructions), tasks given to them, and each task's timeline."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    func,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin

TASK_STATUSES = ("queued", "working", "waiting", "done", "failed", "cancelled")
WAITING_FOR = ("question", "steps")
EVENT_KINDS = ("request", "message", "question", "answer", "lookup", "result", "note", "error")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class AgentSettings(Base):
    """One row: the limits (to confirm)."""

    __tablename__ = "agent_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="one_row"),
        CheckConstraint("task_cap BETWEEN 1 AND 10000", name="task_cap"),
        CheckConstraint("step_cap BETWEEN 5 AND 200", name="step_cap"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    task_cap: Mapped[int] = mapped_column(Integer, server_default="100")  # per person a month
    step_cap: Mapped[int] = mapped_column(Integer, server_default="25")  # per task, then it asks


class Agent(IdMixin, Base):
    """An agent: its own (service) account, what it's for, its instructions and role."""

    __tablename__ = "agents"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), unique=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)
    job: Mapped[str] = mapped_column(String(160))  # one line people see when choosing
    instructions: Mapped[str] = mapped_column(Text, server_default="")
    role_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("roles.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=true())
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class AgentTask(IdMixin, Base):
    """Work given to an agent. `transcript` is the conversation with the model, kept so a
    task can continue after a question; the timeline people see is `TaskEvent`."""

    __tablename__ = "agent_tasks"
    __table_args__ = (
        CheckConstraint(_in("status", TASK_STATUSES), name="status"),
        CheckConstraint(
            "waiting_for IS NULL OR " + _in("waiting_for", WAITING_FOR), name="waiting_for"
        ),
    )

    number: Mapped[str] = mapped_column(String(20), unique=True)
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.id"), index=True)
    given_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    request: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), server_default="queued", index=True)
    waiting_for: Mapped[str | None] = mapped_column(String(10))
    steps: Mapped[int] = mapped_column(Integer, server_default="0")
    step_budget: Mapped[int] = mapped_column(Integer)  # steps allowed before it asks again
    transcript: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")
    input_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    error: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]


class TaskEvent(IdMixin, Base):
    """A line on a task's timeline: the request, the agent's messages and questions, the
    person's answers, what it looked up (never the data), the result, notes, errors."""

    __tablename__ = "agent_task_events"
    __table_args__ = (CheckConstraint(_in("kind", EVENT_KINDS), name="kind"),)

    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_tasks.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(10))
    text: Mapped[str] = mapped_column(Text, server_default="")
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
