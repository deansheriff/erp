"""Setting up agents (ADR 0041): each is a service account with a role, a one-line job,
instructions and on or off; and the limits. Organisation and Super Administrators manage
them (`agents.agent.manage`)."""

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import diff_changes, record_by
from app.authz import service as authz
from app.core.errors import NotFound, ValidationFailed
from app.identity import service as identity
from app.identity.models import User
from app.identity.schemas import Actor
from app.modules.agents import common
from app.modules.agents.models import Agent, AgentTask

NAME_LIMIT, JOB_LIMIT, INSTRUCTIONS_LIMIT = 60, 160, 8000


@dataclass(frozen=True, slots=True)
class AgentInput:
    name: str
    job: str
    instructions: str
    role_id: str
    is_active: bool


@dataclass(frozen=True, slots=True)
class AgentRow:
    agent: Agent
    role: str | None
    tasks_this_month: int


def role_choices(db: Session) -> list[tuple[uuid.UUID, str, list[str]]]:
    """Every role an agent could have, with what makes it unsuitable (if anything)."""
    out = []
    for r in authz.list_roles(db):
        if r.grants_all:
            continue
        out.append((r.id, r.name, common.forbidden_in(authz.role_grants(db, r.id))))
    return out


def list_agents(db: Session, actor: Actor) -> list[AgentRow]:
    common.require(db, actor, common.MANAGE)
    roles = {r.id: r.name for r in authz.list_roles(db)}
    since = common.month_start()
    counts = dict(
        db.execute(
            select(AgentTask.agent_id, func.count())
            .where(AgentTask.created_at >= since)
            .group_by(AgentTask.agent_id)
        ).all()
    )
    return [
        AgentRow(a, roles.get(a.role_id) if a.role_id else None, counts.get(a.id, 0))
        for a in db.scalars(select(Agent).order_by(Agent.name))
    ]


def get(db: Session, actor: Actor, agent_id: uuid.UUID) -> Agent:
    common.require(db, actor, common.MANAGE)
    row = db.get(Agent, agent_id)
    if row is None:
        raise NotFound()
    return row


def _handle(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "agent"
    return f"agent-{slug}-{uuid.uuid4().hex[:6]}"


def _check_role(db: Session, data: AgentInput, errors: dict[str, str]) -> uuid.UUID | None:
    if not data.role_id:
        if data.is_active:
            errors["role_id"] = "Choose a role before turning it on."
        return None
    try:
        role_id = uuid.UUID(data.role_id)
    except ValueError:
        role_id = None
    choice = next((c for c in role_choices(db) if c[0] == role_id), None)
    if choice is None:
        errors["role_id"] = "Choose a role."
    elif choice[2]:
        shown = ", ".join(choice[2][:3]) + ("…" if len(choice[2]) > 3 else "")
        errors["role_id"] = (
            "An agent can't have approval or administration permissions, and this role has "
            f"{len(choice[2])}: {shown}. Choose or make a role without them."
        )
    return role_id


def save(db: Session, actor: Actor, agent_id: uuid.UUID | None, data: AgentInput) -> uuid.UUID:
    common.require(db, actor, common.MANAGE)
    errors: dict[str, str] = {}
    name, job = data.name.strip(), data.job.strip()
    if not 2 <= len(name) <= NAME_LIMIT:
        errors["name"] = f"Give it a name of 2 to {NAME_LIMIT} characters."
    elif db.scalar(
        select(Agent.id).where(func.lower(Agent.name) == name.lower(), Agent.id != agent_id)
    ):
        errors["name"] = "Another agent has this name."
    if not job:
        errors["job"] = "Say in a line what it's for, like 'HR records and job posts'."
    elif len(job) > JOB_LIMIT:
        errors["job"] = f"Keep it under {JOB_LIMIT} characters."
    if len(data.instructions) > INSTRUCTIONS_LIMIT:
        errors["instructions"] = f"Keep the instructions under {INSTRUCTIONS_LIMIT:,} characters."
    role_id = _check_role(db, data, errors)
    if errors:
        raise ValidationFailed(field_errors=errors)

    if agent_id is None:
        user_id = identity.create_service_account(
            db, actor, name=f"{name} (agent)", handle=_handle(name)
        )
        row = Agent(user_id=user_id, name=name, job=job, created_by=actor.user_id)
        db.add(row)
        before: dict[str, object] = {}
    else:
        row = get(db, actor, agent_id)
        before = {
            "name": row.name,
            "job": row.job,
            "role_id": str(row.role_id or ""),
            "is_active": row.is_active,
        }
    row.name, row.job, row.instructions = name, job, data.instructions.strip()
    row.role_id, row.is_active = role_id, data.is_active
    user = db.get(User, row.user_id)
    if user is not None:
        user.full_name = f"{name} (agent)"
    db.flush()
    authz.set_agent_role(db, actor, user_id=row.user_id, role_id=role_id, reason=f"Agent {name}")
    record_by(
        db,
        actor,
        "agents.agent.save",
        entity_type="agent",
        entity_id=str(row.id),
        changes=diff_changes(
            before,
            {"name": name, "job": job, "role_id": str(role_id or ""), "is_active": data.is_active},
        ),
    )
    return row.id


def save_limits(
    db: Session,
    actor: Actor,
    task_cap: str,
    step_cap: str,
    *,
    draft_days: str = "",
    file_days: str = "",
) -> None:
    common.require(db, actor, common.MANAGE)
    errors: dict[str, str] = {}
    values = {}
    checks = [("task_cap", task_cap, 1, 10000), ("step_cap", step_cap, 5, 200)]
    if draft_days:
        checks.append(("draft_days", draft_days, 1, 90))
    if file_days:
        checks.append(("file_days", file_days, 1, 365))
    for key, text, low, high in checks:
        try:
            value = int(text.strip())
        except ValueError:
            value = -1
        if not low <= value <= high:
            errors[key] = f"Enter a whole number from {low} to {high:,}."
        values[key] = value
    if errors:
        raise ValidationFailed(field_errors=errors)
    row = common.settings(db, lock=True)
    before = {key: getattr(row, key) for key in values}
    for key, value in values.items():
        setattr(row, key, value)
    db.flush()
    record_by(
        db,
        actor,
        "agents.settings.update",
        entity_type="agent_settings",
        entity_id="1",
        changes=diff_changes(before, values),
    )


@dataclass(frozen=True, slots=True)
class Usage:
    name: str
    tasks: int
    steps: int
    tokens: int


def usage(db: Session, actor: Actor) -> list[Usage]:
    """This month's use by person."""
    common.require(db, actor, common.MANAGE)
    rows = db.execute(
        select(
            User.full_name,
            func.count(AgentTask.id),
            func.coalesce(func.sum(AgentTask.steps), 0),
            func.coalesce(func.sum(AgentTask.input_tokens + AgentTask.output_tokens), 0),
        )
        .join(User, User.id == AgentTask.given_by)
        .where(AgentTask.created_at >= common.month_start())
        .group_by(User.full_name)
        .order_by(func.count(AgentTask.id).desc())
    ).all()
    return [Usage(n, int(t), int(s), int(k)) for n, t, s, k in rows]
