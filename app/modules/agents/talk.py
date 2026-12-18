"""Agents in Chat (ADR 0041, 18d). Each person has one direct message with each agent.

- **What they say there** goes to the agent's current task with them (the open one most
  recently updated): a reply to its question, more to do while its drafts wait, or the
  go-ahead after its step budget. Said while the agent is working, it waits on the task
  and the agent reads it before it replies. With no open task, it starts a new one,
  counted like any other.
- **The agent posts in the direct message** for every task, wherever it was given: its
  question, its answer, a summary of its drafts with a link to the task page to check and
  confirm them (the form never comes into chat, so nothing sensitive does), a request to
  carry on, or why it couldn't finish. The inbox note and push still come.
- **Files sent in chat** aren't read yet: the agent says to attach them on the Tasks page.

Chat calls in through the hooks registered at the end of `work.py`; this module holds
the parts the run loop needs too.
"""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.identity.schemas import Actor
from app.modules.agents import common
from app.modules.agents.models import Agent, AgentDraft, AgentReply, AgentTask
from app.modules.chat import service as chat

NOTE = "{name} looks things up and drafts changes as you. Nothing changes until you confirm."


def agent_of(db: Session, user_id: uuid.UUID) -> Agent | None:
    return db.scalars(select(Agent).where(Agent.user_id == user_id)).first()


def is_agent(db: Session, user_id: uuid.UUID) -> bool:
    return db.scalar(select(Agent.id).where(Agent.user_id == user_id)) is not None


def _working(agent: Agent) -> bool:
    return agent.is_active and agent.role_id is not None


def listed(db: Session, actor: Actor) -> list[tuple[uuid.UUID, str, str]]:
    if not common.can(db, actor, common.GIVE):
        return []
    rows = db.scalars(
        select(Agent).where(Agent.is_active, Agent.role_id.is_not(None)).order_by(Agent.name)
    )
    return [(a.user_id, a.name, a.job) for a in rows]


def can_talk(db: Session, actor: Actor, user_id: uuid.UUID) -> bool:
    agent = agent_of(db, user_id)
    return agent is not None and _working(agent) and common.can(db, actor, common.GIVE)


def current(db: Session, agent_id: uuid.UUID, person: uuid.UUID) -> AgentTask | None:
    """The open task between them that was updated last: what a message in chat is
    about."""
    return db.scalars(
        select(AgentTask)
        .where(
            AgentTask.agent_id == agent_id,
            AgentTask.given_by == person,
            AgentTask.status.in_(common.OPEN),
        )
        .order_by(AgentTask.updated_at.desc(), AgentTask.created_at.desc())
        .limit(1)
    ).first()


def _status(db: Session, agent: Agent, task: AgentTask | None) -> tuple[str, bool]:
    if not _working(agent):
        return f"{agent.name} is turned off, so it can't take tasks now.", False
    if task is None:
        return "", False
    if task.status in ("queued", "working"):
        return f"{agent.name} is working on {task.number}…", True
    if task.waiting_for == "drafts":
        n = _pending(db, task.id)
        return f"{n} draft{'s' if n != 1 else ''} on {task.number} to check and confirm", False
    if task.waiting_for == "steps":
        return f"Waiting for your go-ahead on {task.number}", False
    return f"Waiting for your answer on {task.number}", False


def info(db: Session, actor: Actor, user_id: uuid.UUID) -> chat.BotInfo | None:
    agent = agent_of(db, user_id)
    if agent is None:
        return None
    task = current(db, agent.id, actor.user_id)
    status, busy = _status(db, agent, task)
    return chat.BotInfo(
        subtitle=agent.job,
        status=status,
        busy=busy,
        link=f"/agents/tasks/{task.id}" if task else "/agents/tasks?tab=all",
        link_label=task.number if task else "Tasks",
        note=NOTE.format(name=agent.name),
    )


def _pending(db: Session, task_id: uuid.UUID) -> int:
    return len(_pending_drafts(db, task_id))


def _pending_drafts(db: Session, task_id: uuid.UUID) -> list[AgentDraft]:
    return list(
        db.scalars(
            select(AgentDraft)
            .where(AgentDraft.task_id == task_id, AgentDraft.status == "pending")
            .order_by(AgentDraft.position)
        )
    )


# ------------------------------------------------------------------ posting


def say(
    db: Session,
    agent: Agent,
    person: uuid.UUID,
    text: str,
    card: dict[str, Any] | None = None,
) -> None:
    """Post in the person's direct message with the agent, if they use chat."""
    if not chat.uses_chat(db, person):
        return
    conversation_id = chat.direct_between(db, person, agent.user_id)
    chat.post_as(db, agent.user_id, conversation_id, text, card)


def _task_link(task: AgentTask, label: str = "") -> dict[str, str]:
    return {"label": label or f"Open {task.number}", "href": f"/agents/tasks/{task.id}"}


def _about(task: AgentTask) -> str:
    request = " ".join(task.request.split())
    return f"{task.number} · {request[:90]}{'…' if len(request) > 90 else ''}"


def asked(db: Session, task: AgentTask, agent: Agent, question: str) -> None:
    say(db, agent, task.given_by, question, {"text": _about(task), "links": [_task_link(task)]})


def _post_replies(db: Session, task: AgentTask, agent: Agent) -> None:
    """Each new reply as its own message, easy to copy, with the figures to check (18f)."""
    for reply in db.scalars(
        select(AgentReply)
        .where(AgentReply.task_id == task.id, AgentReply.posted_at.is_(None))
        .order_by(AgentReply.position)
    ):
        figures = "\n".join(f"• {f['label']}: {f['value']}" for f in reply.figures[:8])
        checks = [{"label": f["label"], "href": f["link"]} for f in reply.figures if f["link"]]
        card = {
            "title": f"Reply to {reply.recipient}",
            "text": (
                f"Figures to check before you copy it:\n{figures}"
                if figures
                else "Check it before you copy it. Nothing is sent from here."
            ),
            "tone": "warning" if figures else "neutral",
            "links": [*checks[:3], _task_link(task)],
        }
        say(db, agent, task.given_by, reply.body, card)
        reply.posted_at = clock.now()


def answered(
    db: Session, task: AgentTask, agent: Agent, text: str, links: list[dict[str, str]]
) -> None:
    _post_replies(db, task, agent)
    drafts = _pending_drafts(db, task.id)
    if drafts:
        n = len(drafts)
        titles = "\n".join(f"• {d.title}" for d in drafts[:6])
        more = f"\n• and {n - 6} more" if n > 6 else ""
        card = {
            "title": f"{n} draft{'s' if n != 1 else ''} to check and confirm",
            "text": f"{titles}{more}\nNothing changes until you confirm.",
            "tone": "warning",
            "links": [_task_link(task, "Open to confirm"), *links],
        }
    else:
        card = {
            "title": f"{task.number} done",
            "text": _about(task),
            "tone": "success",
            "links": [*links, _task_link(task)],
        }
    say(db, agent, task.given_by, text, card)


def needs_go_ahead(db: Session, task: AgentTask, agent: Agent) -> None:
    say(
        db,
        agent,
        task.given_by,
        f"I've taken {task.steps} steps on this. Shall I carry on? Reply here to carry on, "
        "or open the task to stop.",
        {"text": _about(task), "links": [_task_link(task)]},
    )


def failed(db: Session, task: AgentTask, agent: Agent, reason: str, *, unread: int) -> None:
    again = (
        " I didn't get to your last message: send it again to start a new task." if unread else ""
    )
    say(
        db,
        agent,
        task.given_by,
        f"I couldn't finish {task.number}.{again}",
        {
            "title": f"Couldn't finish {task.number}",
            "text": reason[:300],
            "tone": "danger",
            "links": [_task_link(task)],
        },
    )
