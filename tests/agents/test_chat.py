"""Agents in Chat (ADR 0041, 18d): a person's direct message with an agent is one ongoing
conversation. A message continues the current task (an answer, more to do while drafts
wait, the go-ahead) or starts a new one, counted; said while the agent works, it waits
and the agent reads it before it replies. The agent posts its question, answer, a
summary of its drafts with a link (never the form), the go-ahead request and failures
there, for tasks given anywhere. Agents are only messaged directly, by people who may
give tasks, and never get chat's emails."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.authz import engine
from app.authz.models import RoleAssignment
from app.core import clock
from app.core.errors import ValidationFailed
from app.modules.agents import common, run, setup, work
from app.modules.agents.models import Agent, AgentTask
from app.modules.agents.setup import AgentInput
from app.modules.chat import conversations, messages, notices
from app.modules.chat import service as chat
from app.modules.chat.models import ChatMember, Conversation, Message
from tests.agents.conftest import Ag, looks, make_role, says
from tests.agents.test_drafts import HR_AGENT

pytestmark = pytest.mark.db


def _chat_for(ag: Ag, who: str) -> None:
    role = make_role(ag.db, f"Chat {who}", {"chat.conversation.use": "self"})
    ag.db.add(
        RoleAssignment(
            user_id=ag.hr.org.users[who],
            role_id=role.id,
            valid_from=clock.now() - timedelta(minutes=1),
            reason="test",
        )
    )
    ag.db.flush()
    engine.bump_version(ag.db)


def _agent(ag: Ag) -> Agent:
    agent = ag.db.get(Agent, ag.agent_id)
    assert agent is not None
    return agent


def _open(ag: Ag, who: str = "Chi") -> uuid.UUID:
    return conversations.open_direct(ag.db, ag.actor(who), str(_agent(ag).user_id))


def _said(ag: Ag, cid: uuid.UUID) -> list[Message]:
    """What the agent posted, oldest first."""
    return list(
        ag.db.scalars(
            select(Message)
            .where(Message.conversation_id == cid, Message.sender_id == _agent(ag).user_id)
            .order_by(Message.id)
        )
    )


def _conversation(ag: Ag, cid: uuid.UUID) -> Conversation:
    found = ag.db.get(Conversation, cid)
    assert found is not None
    return found


def _tasks(ag: Ag) -> list[AgentTask]:
    return list(ag.db.scalars(select(AgentTask).order_by(AgentTask.created_at, AgentTask.id)))


@pytest.fixture()
def chatty(ag: Ag) -> Ag:
    _chat_for(ag, "Chi")
    return ag


def test_only_people_who_give_tasks_can_message_an_agent(chatty: Ag) -> None:
    ag = chatty
    agent = _agent(ag)
    chi = ag.actor("Chi")
    assert chat.listed_bots(ag.db, chi) == [(agent.user_id, "Femi", "Finance agent")]
    assert agent.user_id not in {u for u, _, _ in conversations.people(ag.db, chi)}
    _chat_for(ag, "Bola")  # uses chat, can't give tasks
    bola = ag.actor("Bola")
    assert chat.listed_bots(ag.db, bola) == []
    with pytest.raises(ValidationFailed):
        conversations.open_direct(ag.db, bola, str(agent.user_id))
    with pytest.raises(ValidationFailed):  # agents are only messaged directly
        conversations.create_group(ag.db, chi, "With Femi", [str(agent.user_id)])
    cid = _open(ag)
    assert cid == _open(ag)  # the one direct message


def test_a_message_starts_a_task_and_the_answer_comes_back_in_chat(chatty: Ag) -> None:
    ag = chatty
    cid = _open(ag)
    ag.brain.turns = [
        looks("find_customers", query="Ade"),
        says("Ade Stores owes ₦86,500.", links=[{"label": "Ade Stores", "url": "/finance/x"}]),
    ]
    messages.send(ag.db, ag.actor("Chi"), cid, "What does Ade Stores owe?")
    [task] = _tasks(ag)
    assert task.request == "What does Ade Stores owe?" and task.status == "queued"
    femi = ag.db.scalars(
        select(ChatMember).where(
            ChatMember.conversation_id == cid, ChatMember.user_id == _agent(ag).user_id
        )
    ).one()
    assert femi.last_read_message_id is not None  # the agent never gets chat's emails
    info = chat.bot_info(ag.db, ag.actor("Chi"), _conversation(ag, cid))
    assert info is not None and info.busy and task.number in info.status

    run.settle(ag.db, task.id)
    assert task.status == "done"
    [reply] = _said(ag, cid)
    assert reply.body == "Ade Stores owes ₦86,500."
    assert reply.card is not None
    assert reply.card["title"] == f"{task.number} done" and reply.card["tone"] == "success"
    assert [link["href"] for link in reply.card["links"]] == [
        "/finance/x",
        f"/agents/tasks/{task.id}",
    ]
    # Done: the next message is a new task, counted.
    messages.send(ag.db, ag.actor("Chi"), cid, "And Lagos Office Supplies?")
    assert len(_tasks(ag)) == 2
    assert common.tasks_this_month(ag.db, ag.hr.org.users["Chi"]) == 2
    assert notices._due(ag.db, None) == []  # nothing for the agent's mailbox


def test_questions_are_answered_and_messages_wait_while_it_works(chatty: Ag) -> None:
    ag = chatty
    cid = _open(ag)
    chi = ag.actor("Chi")
    ag.brain.turns = [says("Which month: November?", kind="question"), says("November it is.")]
    messages.send(ag.db, chi, cid, "Show the unpaid invoices")
    [task] = _tasks(ag)
    run.settle(ag.db, task.id)
    assert task.status == "waiting" and task.waiting_for == "question"
    [question] = _said(ag, cid)
    assert question.body == "Which month: November?"
    assert question.card and question.card["links"][0]["href"] == f"/agents/tasks/{task.id}"

    messages.send(ag.db, chi, cid, "Yes, November")
    assert len(_tasks(ag)) == 1 and task.status == "queued"
    run.settle(ag.db, task.id)
    assert task.status == "done" and _said(ag, cid)[-1].body == "November it is."

    # While it works, what's said waits; it carries on with it after replying.
    ag.brain.turns = [says("Here are the suppliers."), says("And the largest is Dangote.")]
    messages.send(ag.db, chi, cid, "List the suppliers")
    new = _tasks(ag)[-1]
    messages.send(ag.db, chi, cid, "Which is the largest?")
    assert new.pending_messages == ["Which is the largest?"] and len(_tasks(ag)) == 2
    calls = len(ag.brain.calls)
    run.settle(ag.db, new.id)
    assert new.status == "done" and new.pending_messages == []
    assert [m.body for m in _said(ag, cid)[-2:]] == [
        "Here are the suppliers.",
        "And the largest is Dangote.",
    ]
    last = ag.brain.calls[calls + 1]["messages"]
    assert last[-1] == {"role": "user", "content": "Which is the largest?"}


def test_drafts_are_summarised_with_a_link_for_tasks_given_anywhere(chatty: Ag) -> None:
    ag = chatty
    role = make_role(ag.db, "HR drafts", HR_AGENT)
    setup.save(
        ag.db, ag.actor("Ada"), ag.agent_id, AgentInput("Femi", "HR agent", "", str(role.id), True)
    )
    ag.brain.turns = [
        looks("draft_new_employee", first_name="Ngozi", last_name="Okafor", suggested=[]),
        says("I've drafted Ngozi's record."),
    ]
    # Given on the Tasks page: the direct message is made for the reply.
    task_id = work.give(ag.db, ag.actor("Chi"), ag.agent_id, "Add Ngozi Okafor")
    run.settle(ag.db, task_id)
    cid = chat.direct_between(ag.db, ag.hr.org.users["Chi"], _agent(ag).user_id)
    [post] = _said(ag, cid)
    assert post.body == "I've drafted Ngozi's record."
    assert post.card is not None
    assert post.card["title"] == "1 draft to check and confirm"
    assert post.card["tone"] == "warning"
    assert (
        "Ngozi Okafor" in post.card["text"]
        and "Nothing changes until you confirm" in (post.card["text"])
    )
    assert post.card["links"][0] == {"label": "Open to confirm", "href": f"/agents/tasks/{task_id}"}
    info = chat.bot_info(ag.db, ag.actor("Chi"), _conversation(ag, cid))
    assert info is not None and info.status.startswith("1 draft on")

    # More to do while the drafts wait continues the same task.
    messages.send(ag.db, ag.actor("Chi"), cid, "Also start her onboarding")
    assert len(_tasks(ag)) == 1 and _tasks(ag)[0].status == "queued"


def test_go_ahead_turned_off_and_failures_are_said_in_chat(chatty: Ag) -> None:
    ag = chatty
    cid = _open(ag)
    chi = ag.actor("Chi")
    limits = common.settings(ag.db)
    limits.step_cap = 5
    ag.brain.endless_tool = "find_customers"
    messages.send(ag.db, chi, cid, "Look at every customer")
    [task] = _tasks(ag)
    run.settle(ag.db, task.id)
    assert task.waiting_for == "steps"
    assert "Shall I carry on?" in _said(ag, cid)[-1].body
    ag.brain.endless_tool = None
    messages.send(ag.db, chi, cid, "Yes, carry on")  # a message is the go-ahead
    assert task.status == "queued" and task.step_budget == task.steps + 5
    run.settle(ag.db, task.id)
    assert task.status == "done"

    # It fails with a message still waiting: it says so.
    messages.send(ag.db, chi, cid, "Now the suppliers")
    failing = _tasks(ag)[-1]
    messages.send(ag.db, chi, cid, "Only the Lagos ones")
    agent = _agent(ag)
    agent.is_active = False
    run.settle(ag.db, failing.id)
    assert failing.status == "failed"
    last = _said(ag, cid)[-1]
    assert "send it again" in last.body
    assert last.card and last.card["tone"] == "danger" and "turned off" in last.card["text"]

    # Turned off: said back, no task.
    count = len(_tasks(ag))
    messages.send(ag.db, chi, cid, "Hello?")
    assert len(_tasks(ag)) == count
    assert _said(ag, cid)[-1].body == "Femi is turned off, so it can't take tasks now."
    agent.is_active = True

    # Out of tasks this month: said back.
    limits.task_cap = len(_tasks(ag))
    messages.send(ag.db, chi, cid, "One more thing")
    assert "this month's" in _said(ag, cid)[-1].body and len(_tasks(ag)) == count


def test_files_in_chat_point_to_the_tasks_page(chatty: Ag, scanner: object) -> None:
    ag = chatty
    cid = _open(ag)
    messages.send(
        ag.db,
        ag.actor("Chi"),
        cid,
        "",
        messages.Upload("cv.txt", "text/plain", b"Ngozi Okafor, Sales Executive"),
    )
    assert _tasks(ag) == []
    [post] = _said(ag, cid)
    assert post.body == work.FILES_IN_CHAT
    assert post.card and post.card["links"] == [{"label": "Open Tasks", "href": "/agents/tasks"}]
