"""Tasks people give agents (ADR 0041): giving one, answering its questions, letting it
carry on past its step budget, following up once it's done, cancelling, and reading the
list and the timeline. Each person sees only their own tasks. Messages in a direct
message with an agent come in through `from_chat` (18d, see `talk`)."""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.core import clock, numbering
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.files import service as files
from app.identity.schemas import Actor
from app.modules.agents import common, run, talk, tools
from app.modules.agents import files as agent_files
from app.modules.agents.models import Agent, AgentDraft, AgentReply, AgentTask, TaskEvent
from app.modules.agents.tools import drafting
from app.modules.assistant import service as assistant
from app.modules.chat import service as chat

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


@dataclass(frozen=True, slots=True)
class Upload:
    filename: str | None
    content_type: str | None
    data: bytes


def give(
    db: Session,
    actor: Actor,
    agent_id: uuid.UUID | None,
    request: str,
    uploads: list[Upload] | None = None,
) -> uuid.UUID:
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
    uploads = [u for u in uploads or [] if u.data]
    if len(uploads) > agent_files.MAX_FILES:
        errors["files"] = f"Attach up to {agent_files.MAX_FILES} files."
    if errors:
        raise ValidationFailed(field_errors=errors)
    assert agent is not None  # noqa: S101  (checked above)
    if uploads:
        _, kinds = assistant.agents_provider(db)
        if "attached_documents" not in kinds:
            raise ValidationFailed(
                field_errors={
                    "files": "Attached documents haven't been accepted to go to the AI "
                    "provider. A Super Administrator can accept them in Assistant settings."
                }
            )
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
    attached = []
    for upload in uploads:
        try:
            file_id = files.upload(
                db,
                actor,
                purpose_key="agent_attachment",
                entity_id=str(task.id),
                filename=upload.filename,
                declared_mime=upload.content_type,
                data=upload.data,
            )
        except ValidationFailed as exc:
            issue = "; ".join((exc.field_errors or {}).values()) or exc.message
            raise ValidationFailed(
                field_errors={"files": f"{upload.filename or 'A file'}: {issue}"}
            ) from None
        attached.append(
            {
                "id": str(file_id),
                "name": (upload.filename or "file")[:120],
                "size": len(upload.data),
            }
        )
    if attached:
        task.attachments = attached
        task.transcript = [{"role": "user", "content": text, "files": [a["id"] for a in attached]}]
    db.add(
        TaskEvent(
            task_id=task.id,
            kind="request",
            text=text,
            data={"files": attached} if attached else None,
        )
    )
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
    if task.waiting_for == "drafts":  # more to do while drafts wait: they stay
        task.step_budget = task.steps + common.settings(db).step_cap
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
    for draft in db.scalars(
        select(AgentDraft).where(AgentDraft.task_id == task.id, AgentDraft.status == "pending")
    ):
        draft.status, draft.decided_at = "discarded", clock.now()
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
    drafts: list[AgentDraft]
    replies: list[AgentReply]


def get(db: Session, actor: Actor, task_id: uuid.UUID) -> View:
    task = _mine(db, actor, task_id)
    agent = db.get(Agent, task.agent_id)
    assert agent is not None  # noqa: S101  (a foreign key)
    events = list(
        db.scalars(select(TaskEvent).where(TaskEvent.task_id == task.id).order_by(TaskEvent.id))
    )
    choice = next((c for c in choices(db, actor) if c.agent.id == agent.id), None)
    left = max(0, common.settings(db).task_cap - common.tasks_this_month(db, actor.user_id))
    replies = list(
        db.scalars(
            select(AgentReply).where(AgentReply.task_id == task.id).order_by(AgentReply.position)
        )
    )
    return View(
        task, agent, events, choice.areas if choice else [], left, drafts_of(db, task.id), replies
    )


def tasks_left(db: Session, actor: Actor) -> int:
    return max(0, common.settings(db).task_cap - common.tasks_this_month(db, actor.user_id))


# ------------------------------------------------------------------ drafts (18b)


def drafts_of(db: Session, task_id: uuid.UUID) -> list[AgentDraft]:
    return list(
        db.scalars(
            select(AgentDraft).where(AgentDraft.task_id == task_id).order_by(AgentDraft.position)
        )
    )


def _draft(db: Session, actor: Actor, draft_id: uuid.UUID) -> tuple[AgentDraft, AgentTask]:
    common.require(db, actor, common.GIVE)
    draft = db.scalars(
        select(AgentDraft).where(AgentDraft.id == draft_id).with_for_update()
    ).first()
    if draft is None:
        raise NotFound()
    task = _mine(db, actor, draft.task_id, lock=True)
    return draft, task


def _settle(db: Session, task: AgentTask) -> None:
    """Once nothing's left to confirm, a task waiting on drafts is done."""
    if (
        task.status == "waiting"
        and task.waiting_for == "drafts"
        and not run.pending_drafts(db, task.id)
    ):
        task.status, task.waiting_for = "done", None
        task.finished_at = task.updated_at = clock.now()


def draft_task_id(db: Session, actor: Actor, draft_id: uuid.UUID) -> uuid.UUID:
    """The task a draft belongs to, if it's this person's."""
    draft = db.get(AgentDraft, draft_id)
    if draft is None:
        raise NotFound()
    return _mine(db, actor, draft.task_id).id


def remember_problem(
    db: Session, draft_id: uuid.UUID, submitted: dict[str, str], exc: Exception
) -> None:
    """Keep the person's corrections (never the blanks) and why it failed, after the
    attempt was rolled back."""
    draft = db.get(AgentDraft, draft_id)
    kind = drafting.KINDS.get(draft.kind) if draft else None
    if draft is None or kind is None or draft.status != "pending":
        return
    blanks = {f.name for f in kind.fields if f.blank}
    submitted = drafting.pack(kind, submitted)
    draft.values = {
        **draft.values,
        **{k: v.strip() for k, v in submitted.items() if k in draft.values and k not in blanks},
    }
    if isinstance(exc, ValidationFailed) and exc.field_errors:
        draft.error = "; ".join(exc.field_errors.values())[:300]
    else:
        draft.error = (getattr(exc, "message", "") or "It couldn't be confirmed.")[:300]
    db.flush()


def confirm(
    db: Session, actor: Actor, draft_id: uuid.UUID, submitted: dict[str, str] | None = None
) -> AgentDraft:
    """Confirm a draft as it stands, or with the person's corrections and the blanks they
    filled. It runs as them; a problem leaves it pending with the reason. Values typed
    into blanks are used, never stored on the draft."""
    draft, task = _draft(db, actor, draft_id)
    if draft.status != "pending":
        raise Conflict("This draft has already been decided.")
    kind = drafting.KINDS.get(draft.kind)
    if kind is None:
        raise Conflict("Drafts of this kind can't be confirmed any more.")
    blanks = {f.name for f in kind.fields if f.blank}
    values = dict(draft.values)
    secret: dict[str, str] = {}
    if submitted is not None:
        submitted = drafting.pack(kind, submitted)
    for f in kind.fields:
        if submitted is None or f.name not in submitted:
            continue
        text = str(submitted[f.name]).strip()
        if f.name in blanks:
            secret[f.name] = text
        else:
            values[f.name] = text
    missing = {
        f.name: "This is required." for f in kind.fields if f.required and not values.get(f.name)
    }
    if missing:
        draft.values = values
        raise ValidationFailed(field_errors=missing)
    try:
        with db.begin_nested():
            made, link = kind.apply(
                db, actor, {**values, **secret}, drafting.make_resolver(db, task.id)
            )
    except (ValidationFailed, Conflict, PermissionDenied, NotFound) as exc:
        draft.values = values
        draft.error = (getattr(exc, "message", "") or "This couldn't be confirmed.")[:300]
        raise
    edited = sorted(k for k in values if values.get(k) != draft.proposed.get(k))
    draft.values = values
    draft.status, draft.decided_at, draft.error = "confirmed", clock.now(), None
    draft.result_id, draft.link = made, link
    db.flush()
    record_by(
        db,
        actor,
        "agents.draft.confirm",
        entity_type="agent_task",
        entity_id=str(task.id),
        changes={
            "draft": draft.position,
            "kind": draft.kind,
            "edited": edited,
            "filled": sorted(k for k, v in secret.items() if v),
        },
    )
    _settle(db, task)
    return draft


def discard(db: Session, actor: Actor, draft_id: uuid.UUID) -> None:
    draft, task = _draft(db, actor, draft_id)
    if draft.status != "pending":
        raise Conflict("This draft has already been decided.")
    draft.status, draft.decided_at = "discarded", clock.now()
    db.flush()
    record_by(
        db,
        actor,
        "agents.draft.discard",
        entity_type="agent_task",
        entity_id=str(task.id),
        changes={"draft": draft.position, "kind": draft.kind},
    )
    _settle(db, task)


@dataclass(frozen=True, slots=True)
class ConfirmAll:
    confirmed: int
    stopped_at: AgentDraft | None  # the draft that couldn't be confirmed
    problem: str | None


def confirm_all(db: Session, actor: Actor, task_id: uuid.UUID) -> ConfirmAll:
    """Confirm the task's pending drafts in order as they stand; stop at the first one
    that can't be (it keeps its reason)."""
    _mine(db, actor, task_id)
    done = 0
    for draft in drafts_of(db, task_id):
        if draft.status != "pending":
            continue
        try:
            with db.begin_nested():
                confirm(db, actor, draft.id)
        except (ValidationFailed, Conflict, PermissionDenied, NotFound) as exc:
            if isinstance(exc, ValidationFailed) and exc.field_errors:
                problem = "; ".join(exc.field_errors.values())
            else:
                problem = getattr(exc, "message", "") or "It couldn't be confirmed."
            draft.error = problem[:300]
            return ConfirmAll(done, draft, problem)
        done += 1
    return ConfirmAll(done, None, None)


def expire_due(db: Session) -> int:
    """Drafts left unconfirmed past the draft lifetime (the hourly task)."""
    days = common.settings(db).draft_days
    cutoff = clock.now() - timedelta(days=days)
    rows = list(
        db.scalars(
            select(AgentDraft)
            .where(AgentDraft.status == "pending", AgentDraft.created_at < cutoff)
            .with_for_update(skip_locked=True)
        )
    )
    tasks: dict[uuid.UUID, AgentTask] = {}
    for draft in rows:
        draft.status, draft.decided_at = "expired", clock.now()
        task = tasks.get(draft.task_id) or db.get(AgentTask, draft.task_id)
        if task is not None:
            tasks[task.id] = task
    for task in tasks.values():
        db.add(
            TaskEvent(
                task_id=task.id,
                kind="note",
                text=f"Drafts left unconfirmed for {days} days expired.",
            )
        )
        _settle(db, task)
    db.flush()
    return len(rows)


def remove_old_files(db: Session) -> int:
    """Files attached to tasks that ended longer ago than the keeping period (the daily
    task). A file a confirmed draft filed elsewhere (a CV on a record) stays there."""
    days = common.settings(db).file_days
    cutoff = clock.now() - timedelta(days=days)
    removed = 0
    for task in db.scalars(
        select(AgentTask).where(
            AgentTask.status.in_(("done", "failed", "cancelled")),
            AgentTask.finished_at < cutoff,
            AgentTask.attachments != [],
        )
    ):
        live = [a for a in task.attachments if not a.get("removed")]
        if not live:
            continue
        files.unlink_by_system(
            db,
            entity_type="agent_task",
            entity_ids=[str(task.id)],
            reason=f"Agents: files kept {days} days after the task ended",
        )
        task.attachments = [{**a, "removed": True} for a in task.attachments]
        db.add(
            TaskEvent(
                task_id=task.id,
                kind="note",
                text=f"The attached files were deleted {days} days after the task ended.",
            )
        )
        removed += len(live)
    db.flush()
    return removed


FILE_STATES = {
    "pending_scan": ("neutral", "Checking for viruses…"),
    "clean": ("success", "Ready"),
    "infected": ("danger", "Blocked: infected"),
    "quarantined": ("danger", "Blocked"),
    "deleted": ("neutral", "Deleted"),
}


def file_states(db: Session, task: AgentTask) -> dict[str, tuple[str, str]]:
    """Each attachment's state for the timeline: (tone, label)."""
    status = files.statuses(db, [uuid.UUID(a["id"]) for a in task.attachments])
    out = {}
    for a in task.attachments:
        key = "deleted" if a.get("removed") else status.get(uuid.UUID(a["id"]), "deleted")
        out[a["id"]] = FILE_STATES.get(key, FILE_STATES["deleted"])
    return out


# ------------------------------------------------------------------ chat (18d)

FILES_IN_CHAT = (
    "I can't open files sent in chat yet. To give me a file, attach it to a task on the Tasks page."
)


def from_chat(
    db: Session, actor: Actor, agent_user_id: uuid.UUID, body: str, attached: bool
) -> None:
    """A message to an agent in chat: it continues the current task with this person, or
    starts a new one. Anything that stops it is said back in the chat."""
    agent = talk.agent_of(db, agent_user_id)
    if agent is None:
        return
    text = body.strip()[:REQUEST_LIMIT]
    if attached:
        talk.say(db, agent, actor.user_id, FILES_IN_CHAT, {"links": [_tasks_link()]})
    if not text:
        return
    if not common.can(db, actor, common.GIVE):
        talk.say(
            db,
            agent,
            actor.user_id,
            "You can't give tasks to AI agents yet. An administrator can give you access.",
        )
        return
    if not agent.is_active or agent.role_id is None:
        talk.say(
            db, agent, actor.user_id, f"{agent.name} is turned off, so it can't take tasks now."
        )
        return
    task = talk.current(db, agent.id, actor.user_id)
    try:
        with db.begin_nested():
            if task is None:
                give(db, actor, agent.id, text)
            elif task.status in ("queued", "working"):  # it reads this before it replies
                task.pending_messages = [*task.pending_messages, text]
                db.add(TaskEvent(task_id=task.id, kind="answer", text=text))
            elif task.waiting_for == "steps":  # a message is the go-ahead
                task.step_budget = task.steps + common.settings(db).step_cap
                task.transcript = [*task.transcript, {"role": "user", "content": text}]
                task.status, task.waiting_for, task.updated_at = "queued", None, clock.now()
                db.add(TaskEvent(task_id=task.id, kind="answer", text=text))
                run.queue(db, task.id)
            else:
                reply(db, actor, task.id, text)
            db.flush()
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        reason = (
            "; ".join((exc.field_errors or {}).values())
            if isinstance(exc, ValidationFailed)
            else ""
        )
        talk.say(
            db,
            agent,
            actor.user_id,
            reason or exc.message or "I couldn't take that on.",
            {"links": [_tasks_link()]},
        )


def _tasks_link() -> dict[str, str]:
    return {"label": "Open Tasks", "href": "/agents/tasks"}


chat.register_bot(
    chat.BotHooks(
        is_bot=talk.is_agent,
        listed=talk.listed,
        can_talk=talk.can_talk,
        received=from_chat,
        info=talk.info,
    )
)
