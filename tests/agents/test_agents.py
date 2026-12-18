"""The AI workforce, stage 18a (ADR 0041): setting agents up, what an agent may use for a
person (both must hold it, and its data must be accepted), giving tasks and the limits,
running a task (lookups, questions, answers, the step budget, failures), and privacy."""

import json

import pytest
from sqlalchemy import select

from app.audit.models import AuditLog
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.models import User
from app.modules.agents import common, run, setup, tools, work
from app.modules.agents.models import Agent, AgentTask, TaskEvent
from app.modules.agents.setup import AgentInput
from app.notifications.models import Notification
from tests.agents.conftest import Ag, looks, make_role, says

pytestmark = pytest.mark.db


def _task(ag: Ag, request: str = "Who works in Finance?") -> AgentTask:
    task_id = work.give(ag.db, ag.actor("Chi"), ag.agent_id, request)
    task = ag.db.get(AgentTask, task_id)
    assert task is not None
    return task


def _events(ag: Ag, task: AgentTask) -> list[tuple[str, str]]:
    rows = ag.db.scalars(
        select(TaskEvent).where(TaskEvent.task_id == task.id).order_by(TaskEvent.id)
    )
    return [(e.kind, e.text) for e in rows]


def test_an_agent_is_a_service_account_with_a_safe_role(ag: Ag) -> None:
    agent = ag.db.get(Agent, ag.agent_id)
    assert agent is not None
    user = ag.db.get(User, agent.user_id)
    assert user is not None and user.full_name == "Femi (agent)"
    assert user.email.startswith("agent-femi-")
    hr_manager = ag.hr.people.role("hr_manager")
    with pytest.raises(ValidationFailed) as exc:
        setup.save(
            ag.db,
            ag.actor("Ada"),
            ag.agent_id,
            AgentInput("Femi", "Finance agent", "", str(hr_manager.id), True),
        )
    assert "approval or administration" in (exc.value.field_errors or {})["role_id"]
    with pytest.raises(ValidationFailed) as exc:
        setup.save(ag.db, ag.actor("Ada"), None, AgentInput("femi", "Another", "", "", False))
    assert "name" in (exc.value.field_errors or {})
    with pytest.raises(ValidationFailed) as exc:
        setup.save(ag.db, ag.actor("Ada"), None, AgentInput("Kemi", "Writer", "", "", True))
    assert "role_id" in (exc.value.field_errors or {})  # can't be on without a role
    with pytest.raises(PermissionDenied):
        setup.list_agents(ag.db, ag.actor("Chi"))
    assert [r.agent.name for r in setup.list_agents(ag.db, ag.actor("Ada"))] == ["Femi"]
    with pytest.raises(ValidationFailed):
        setup.save_limits(ag.db, ag.actor("Ada"), "0", "25")
    setup.save_limits(ag.db, ag.actor("Ada"), "3", "6")
    assert (common.settings(ag.db).task_cap, common.settings(ag.db).step_cap) == (3, 6)
    assert common.forbidden_for_agents("expenses.claim.approve_finance")
    assert common.forbidden_for_agents("finance.journal.post")
    assert common.forbidden_for_agents("system.ai.manage")
    assert not common.forbidden_for_agents("finance.customer.read")


def test_only_what_both_may_do_and_only_accepted_data(ag: Ag) -> None:
    agent = ag.db.get(Agent, ag.agent_id)
    assert agent is not None
    chi = ag.hr.org.users["Chi"]
    every = frozenset({"directory", "hr_records", "business_records", "personal_details"})
    names = [
        t.name for t in tools.offered(ag.db, asker_id=chi, agent_user_id=agent.user_id, kinds=every)
    ]
    # Chi can't read suppliers or stock, and the agent can't read jobs.
    assert names == [
        "customer_account",  # for replies (18f)
        "draft_expense_claim",  # their own claim (18e)
        "find_customers",
        "find_people",
        "my_expense_claims",
        "my_leave",
        "write_reply",  # needs only Chi's permission (18f)
    ]
    names = [
        t.name
        for t in tools.offered(
            ag.db, asker_id=chi, agent_user_id=agent.user_id, kinds=frozenset({"directory"})
        )
    ]
    assert names == ["find_people", "write_reply"]
    # An agent with a narrower scope than the person isn't offered the tool.
    narrow = make_role(ag.db, "Narrow", {"hr.employee.read": "team"})
    setup.save(
        ag.db,
        ag.actor("Ada"),
        ag.agent_id,
        AgentInput("Femi", "Finance agent", "", str(narrow.id), True),
    )
    offered = tools.offered(ag.db, asker_id=chi, agent_user_id=agent.user_id, kinds=every)
    assert [t.name for t in offered] == ["write_reply"]  # touches no records (18f)
    assert [c.areas for c in work.choices(ag.db, ag.actor("Chi"))] == [["Replies"]]


def test_giving_tasks_and_the_limits(ag: Ag) -> None:
    with pytest.raises(PermissionDenied):
        work.give(ag.db, ag.actor("Bola"), ag.agent_id, "Hello")
    with pytest.raises(ValidationFailed) as exc:
        work.give(ag.db, ag.actor("Chi"), None, " ")
    assert set(exc.value.field_errors or {}) == {"agent_id", "request"}
    setup.save_limits(ag.db, ag.actor("Ada"), "1", "25")
    task = _task(ag)
    assert task.number == "TSK-00001" and task.status == "queued" and task.step_budget == 25
    assert ag.db.info.get(run.RUN_PENDING) == {task.id}  # a worker is asked after commit
    with pytest.raises(Conflict, match="this month's 1 tasks"):
        _task(ag)
    setup.save_limits(ag.db, ag.actor("Ada"), "100", "25")
    from app.modules.assistant import setup as assistant_setup

    assistant_setup.turn_off(ag.db, ag.actor("Ada"))
    with pytest.raises(Conflict, match="assistant is off"):
        _task(ag)


def test_a_task_looks_things_up_and_answers(ag: Ag) -> None:
    ag.brain.turns = [
        looks("find_people", query="Finance"),
        says(
            "**Bola** heads Finance.",
            links=[
                {"label": "Directory", "url": "/directory?q=Bola+Test"},
                {"label": "Elsewhere", "url": "https://evil.example.com"},
                {"label": "Protocol-relative", "url": "//evil.example.com"},
            ],
        ),
    ]
    task = _task(ag)
    run.settle(ag.db, task.id)
    assert task.status == "done" and task.steps == 2 and task.finished_at is not None
    assert task.input_tokens == 1700 and task.output_tokens == 160
    kinds = [k for k, _ in _events(ag, task)]
    assert kinds == ["request", "lookup", "result"]
    assert _events(ag, task)[1][1] == "Searched the directory for “Finance”"
    result = ag.db.scalars(select(TaskEvent).where(TaskEvent.kind == "result")).one()
    assert result.data == {"links": [{"label": "Directory", "url": "/directory?q=Bola+Test"}]}
    first, second = ag.brain.calls
    assert "You are Femi" in first["system"] and "Keep answers short." in first["system"]
    assert {t.name for t in first["tools"]} >= {"find_people", "find_customers"}
    tool_result = second["messages"][-1]
    assert tool_result["role"] == "tool"
    found = json.loads(tool_result["content"])
    assert "Bola Test" in [p["name"] for p in found["people"]]
    assert all("work_email" in p for p in found["people"])  # personal details accepted
    audit = ag.db.scalars(
        select(AuditLog).where(
            AuditLog.action == "agents.tool.read", AuditLog.entity_id == str(task.id)
        )
    ).one()
    assert audit.changes == {"tool": "find_people", "area": "People"}
    told = ag.db.scalars(
        select(Notification.title).where(Notification.user_id == ag.hr.org.users["Chi"])
    ).all()
    assert "Femi finished TSK-00001" in told


def test_personal_details_stay_home_unless_accepted(ag: Ag) -> None:
    ag.enable(("directory",))
    ag.brain.turns = [looks("find_people", query="Bola"), says("Found.")]
    task = _task(ag)
    run.settle(ag.db, task.id)
    found = json.loads(ag.brain.calls[1]["messages"][-1]["content"])
    assert found["people"] and all("work_email" not in p for p in found["people"])


def test_questions_answers_and_follow_ups(ag: Ag) -> None:
    ag.brain.turns = [says("Which year?", kind="question"), says("12 days left.")]
    task = _task(ag, "How much leave have I got?")
    run.settle(ag.db, task.id)
    assert (task.status, task.waiting_for) == ("waiting", "question")
    with pytest.raises(NotFound):  # only the person who gave it
        work.reply(ag.db, ag.actor("Ada"), task.id, "2026")
    with pytest.raises(ValidationFailed):
        work.reply(ag.db, ag.actor("Chi"), task.id, " ")
    work.reply(ag.db, ag.actor("Chi"), task.id, "This year")
    assert task.status == "queued"
    run.settle(ag.db, task.id)
    assert task.status == "done"
    roles = [m["role"] for m in ag.brain.calls[-1]["messages"]]
    assert roles == ["user", "assistant", "user"]
    ag.brain.turns = [says("Also 2 days pending.")]
    work.reply(ag.db, ag.actor("Chi"), task.id, "And pending?")
    assert task.step_budget == task.steps + 25
    run.settle(ag.db, task.id)
    assert task.status == "done"
    assert [k for k, _ in _events(ag, task)] == [
        "request",
        "question",
        "answer",
        "result",
        "answer",
        "result",
    ]


def test_the_step_budget_asks_to_carry_on(ag: Ag) -> None:
    setup.save_limits(ag.db, ag.actor("Ada"), "100", "5")
    ag.brain.endless_tool = "find_people"
    task = _task(ag)
    run.settle(ag.db, task.id)
    assert (task.status, task.waiting_for, task.steps) == ("waiting", "steps", 5)
    with pytest.raises(Conflict):
        work.reply(ag.db, ag.actor("Chi"), task.id, "Go on")
    work.carry_on(ag.db, ag.actor("Chi"), task.id, go_on=True)
    assert task.status == "queued" and task.step_budget == 10
    run.settle(ag.db, task.id)
    assert task.steps == 10 and task.waiting_for == "steps"
    work.carry_on(ag.db, ag.actor("Chi"), task.id, go_on=False)
    assert task.status == "cancelled"


def test_failures_and_cancelling(ag: Ag) -> None:
    ag.brain.turns = [looks("find_suppliers", query=""), says("Nothing there.")]
    task = _task(ag)
    run.settle(ag.db, task.id)
    unknown = json.loads(ag.brain.calls[1]["messages"][-1]["content"])
    assert "no tool called find_suppliers" in unknown["error"]  # not offered to Chi
    assert task.status == "done"

    second = _task(ag)
    work.cancel(ag.db, ag.actor("Chi"), second.id)
    assert second.status == "cancelled"
    assert run.step(ag.db, second.id) is False
    with pytest.raises(Conflict):
        work.cancel(ag.db, ag.actor("Chi"), second.id)

    third = _task(ag)
    agent = ag.db.get(Agent, ag.agent_id)
    assert agent is not None
    agent.is_active = False
    run.settle(ag.db, third.id)
    assert third.status == "failed" and third.error == "Femi has been turned off."


def test_the_list_and_the_timeline(ag: Ag) -> None:
    ag.brain.turns = [says("Which team?", kind="question")]
    task = _task(ag)
    run.settle(ag.db, task.id)
    rows, counts = work.mine(ag.db, ag.actor("Chi"), "waiting")
    assert [r.task.id for r in rows] == [task.id] and counts["waiting"] == 1 and counts["all"] == 1
    assert work.mine(ag.db, ag.actor("Chi"), "done")[0] == []
    with pytest.raises(PermissionDenied):
        work.mine(ag.db, ag.actor("Bola"))
    v = work.get(ag.db, ag.actor("Chi"), task.id)
    assert v.agent.name == "Femi" and "Customers" in v.areas and v.tasks_left == 99
