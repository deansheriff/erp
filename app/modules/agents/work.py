"""Tasks people give agents (ADR 0041): giving one, answering its questions, letting it
carry on past its step budget, following up once it's done, cancelling, and reading the
list and the timeline. Each person sees only their own tasks."""

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.core import clock, numbering
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.schemas import Actor
from app.modules.agents import common, run, tools
from app.modules.agents.models import Agent, AgentTask, TaskEvent
from app.modules.assistant import service as assistant

REQUEST_LIMIT = 4000
TABS = {
    "waiting": ("waiting",),
    "working": ("queued", "working"),
    "done": ("done",),
    "all": None,
}


@dataclass(frozen=True, slots=True)
class Choice:
    agent: Agent
    areas: list[str]  # what it can look up for this person


def choices(db: Session, actor: Actor) -> list[Choice]:
    """The agents this person may give tasks to, with what each can do for them."""
    if not common.can(db, actor, common.GIVE):
        return []
    try:
        _, kinds = assistant.agents_provider(db)
    except Conflict:
        kinds = frozenset()
    out = []
    for agent in db.scalars(
        select(Agent).where(Agent.is_active, Agent.role_id.is_not(None)).order_by(Agent.name)
    ):
        offered = tools.offered(
            db, asker_id=actor.user_id, agent_user_id=agent.user_id, kinds=kinds
        )
        out.append(Choice(agent, sorted({t.area for t in offered})))
    return out


def problem(db: Session) -> str | None:
    """Why no task can be given now, if anything."""
    return assistant.agents_problem(db)


def give(db: Session, actor: Actor, agent_id: uuid.UUID | None, request: str) -> uuid.UUID:
    common.require(db, actor, common.GIVE)
    errors: dict[str, str] = {}
    agent = db.get(Agent, agent_id) if agent_id else None
    if agent is None or not agent.is_active or agent.role_id is None:
        errors["agent_id"] = "Choose an agent."
    text = request.strip()
    if not text:
        errors["request"] = "Say what you need."
    elif len(text) > REQUEST_LIMIT:
        errors["request"] = f"Keep it under {REQUEST_LIMIT:,} characters."
    if errors:
        raise ValidationFailed(field_errors=errors)
    assert agent is not None  # noqa: S101  (checked above)
    why = problem(db)
    if why:
        raise Conflict(why)
    limits = common.settings(db)
    if common.tasks_this_month(db, actor.user_id) >= limits.task_cap:
        raise Conflict(f"You've given this month's {limits.task_cap} tasks. They reset on the 1st.")
    task = AgentTask(
        number=numbering.next_number(db, "agent_task"),
        agent_id=agent.id,
        given_by=actor.user_id,
        request=text,
        status="queued",
        step_budget=limits.step_cap,
        transcript=[{"role": "user", "content": text}],
    )
    db.add(task)
    db.flush()
    db.add(TaskEvent(task_id=task.id, kind="request", text=text))
    record_by(
        db,
        actor,
        "agents.task.give",
        entity_type="agent_task",
        entity_id=str(task.id),
        changes={"agent": agent.name},
    )
    run.queue(db, task.id)
    return task.id


def _mine(db: Session, actor: Actor, task_id: uuid.UUID, *, lock: bool = False) -> AgentTask:
    query = select(AgentTask).where(AgentTask.id == task_id)
    task = db.scalars(query.with_for_update() if lock else query).first()
    if task is None or task.given_by != actor.user_id:
        raise NotFound()
    return task


def reply(db: Session, actor: Actor, task_id: uuid.UUID, text: str) -> None:
    """Answer the agent's question, or add more once it's done. The agent picks it up."""
    common.require(db, actor, common.GIVE)
    task = _mine(db, actor, task_id, lock=True)
    text = text.strip()
    if not text:
        raise ValidationFailed(field_errors={"reply": "Write your reply."})
    if len(text) > REQUEST_LIMIT:
        raise ValidationFailed(
            field_errors={"reply": f"Keep it under {REQUEST_LIMIT:,} characters."}
        )
    if task.status in ("queued", "working"):
        raise Conflict("The agent is still working. Wait for it to finish or ask.")
    if task.status in ("failed", "cancelled"):
        raise Conflict("This task has ended. Give a new task instead.")
    if task.waiting_for == "steps":
        raise Conflict("Choose whether the agent should carry on first.")
    limits = common.settings(db)
    if task.status == "done":
        task.step_budget = task.steps + limits.step_cap  # a follow-up gets fresh steps
        task.finished_at = None
    task.transcript = [*task.transcript, {"role": "user", "content": text}]
    task.status, task.waiting_for, task.updated_at = "queued", None, clock.now()
    db.add(TaskEvent(task_id=task.id, kind="answer", text=text))
    db.flush()
    run.queue(db, task.id)


def carry_on(db: Session, actor: Actor, task_id: uuid.UUID, *, go_on: bool) -> None:
    """After the step budget: carry on for another budget's worth, or stop here."""
    common.require(db, actor, common.GIVE)
    task = _mine(db, actor, task_id, lock=True)
    if task.status != "waiting" or task.waiting_for != "steps":
        raise Conflict("The agent isn't waiting for a go-ahead.")
    if go_on:
        task.step_budget = task.steps + common.settings(db).step_cap
        task.status, task.waiting_for, task.updated_at = "queued", None, clock.now()
        db.add(TaskEvent(task_id=task.id, kind="answer", text="Carry on."))
        run.queue(db, task.id)
    else:
        _end(db, task, "Stopped here.")
    db.flush()


def _end(db: Session, task: AgentTask, note: str) -> None:
    task.status, task.waiting_for = "cancelled", None
    task.finished_at = task.updated_at = clock.now()
    db.add(TaskEvent(task_id=task.id, kind="note", text=note))


def cancel(db: Session, actor: Actor, task_id: uuid.UUID) -> None:
    task = _mine(db, actor, task_id, lock=True)
    if task.status not in common.OPEN:
        raise Conflict("This task has already ended.")
    _end(db, task, "Cancelled.")
    db.flush()
    record_by(db, actor, "agents.task.cancel", entity_type="agent_task", entity_id=str(task.id))


# ------------------------------------------------------------------ reading


@dataclass(frozen=True, slots=True)
class Row:
    task: AgentTask
    agent: str


def mine(db: Session, actor: Actor, tab: str = "waiting") -> tuple[list[Row], dict[str, int]]:
    if not common.can(db, actor, common.GIVE):
        raise PermissionDenied()
    names = dict(db.execute(select(Agent.id, Agent.name)).all())
    counts = dict(
        db.execute(
            select(AgentTask.status, func.count())
            .where(AgentTask.given_by == actor.user_id)
            .group_by(AgentTask.status)
        ).all()
    )
    tally = {
        key: sum(counts.get(s, 0) for s in statuses) if statuses else sum(counts.values())
        for key, statuses in TABS.items()
    }
    statuses = TABS.get(tab, TABS["waiting"])
    query = select(AgentTask).where(AgentTask.given_by == actor.user_id)
    if statuses:
        query = query.where(AgentTask.status.in_(statuses))
    rows = db.scalars(query.order_by(AgentTask.updated_at.desc()).limit(200))
    return [Row(t, names.get(t.agent_id, "")) for t in rows], tally


@dataclass(frozen=True, slots=True)
class View:
    task: AgentTask
    agent: Agent
    events: list[TaskEvent]
    areas: list[str]
    tasks_left: int


def get(db: Session, actor: Actor, task_id: uuid.UUID) -> View:
    task = _mine(db, actor, task_id)
    agent = db.get(Agent, task.agent_id)
    assert agent is not None  # noqa: S101  (a foreign key)
    events = list(
        db.scalars(select(TaskEvent).where(TaskEvent.task_id == task.id).order_by(TaskEvent.id))
    )
    choice = next((c for c in choices(db, actor) if c.agent.id == agent.id), None)
    left = max(0, common.settings(db).task_cap - common.tasks_this_month(db, actor.user_id))
    return View(task, agent, events, choice.areas if choice else [], left)


def tasks_left(db: Session, actor: Actor) -> int:
    return max(0, common.settings(db).task_cap - common.tasks_this_month(db, actor.user_id))
