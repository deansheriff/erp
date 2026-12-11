"""Drafts (ADR 0041, 18b): an agent drafts changes, nothing is written until the person
confirms; they can correct values and fill blanks the agent never sees (never stored on
the draft); later drafts can name what an earlier one makes; Confirm all stops at the
first problem; drafts can be discarded, expire, and are discarded with the task."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.audit.models import AuditLog
from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.modules.agents import run, setup, tools, work
from app.modules.agents.models import Agent, AgentDraft, AgentTask
from app.modules.agents.setup import AgentInput
from app.modules.hr.models import Checklist, Employee
from app.modules.recruitment.models import JobRequisition
from app.org.models import Department
from tests.agents.conftest import Ag, looks, make_role, says
from tests.hr.conftest import add_templates

pytestmark = pytest.mark.db

HR_AGENT = {
    "hr.employee.read": "organization",
    "hr.employee.create": "organization",
    "hr.employee.update": "organization",
    "hr.checklist.manage": "organization",
    "org.structure.read": "organization",
    "recruitment.requisition.raise": "organization",
}


@pytest.fixture()
def hrag(ag: Ag) -> Ag:
    role = make_role(ag.db, "HR drafts", HR_AGENT)
    setup.save(
        ag.db, ag.actor("Ada"), ag.agent_id, AgentInput("Femi", "HR agent", "", str(role.id), True)
    )
    return ag


def _run(ag: Ag, request: str) -> AgentTask:
    task_id = work.give(ag.db, ag.actor("Chi"), ag.agent_id, request)
    run.settle(ag.db, task_id)
    task = ag.db.get(AgentTask, task_id)
    assert task is not None
    return task


def _drafts(ag: Ag, task: AgentTask) -> list[AgentDraft]:
    return work.drafts_of(ag.db, task.id)


def test_the_new_employee_draft_never_offers_sensitive_fields(hrag: Ag) -> None:
    agent = hrag.db.get(Agent, hrag.agent_id)
    assert agent is not None
    offered = {
        t.name: t
        for t in tools.offered(
            hrag.db,
            asker_id=hrag.hr.org.users["Chi"],
            agent_user_id=agent.user_id,
            kinds=frozenset({"directory", "personal_details", "business_records"}),
        )
    }
    assert {"draft_new_employee", "draft_onboarding", "draft_requisition", "find_positions"} <= set(
        offered
    )
    assert "draft_position" not in offered  # Chi can't assign positions
    fields = set(offered["draft_new_employee"].parameters["properties"])
    assert {"first_name", "phone", "date_of_birth", "branch_id"} <= fields
    assert not fields & {"nin", "tin", "bvn", "account_number", "bank_name", "rsa_pin"}


def test_drafting_then_confirming_a_new_hire(hrag: Ag) -> None:
    add_templates(hrag.db, hrag.hr)
    hrag.brain.turns = [
        looks(
            "draft_new_employee",
            first_name="Ngozi",
            last_name="Okafor",
            work_email="ngozi.okafor@adeyemiholdings.ng",
            branch_id="Atlantis",
            gender="Female",
            hire_date="2027-01-05",
            phone="0803 123 4567",
        ),
        looks("draft_onboarding", employee_id="draft:1"),
        says("I've drafted Ngozi's record and her onboarding."),
    ]
    task = _run(hrag, "Add Ngozi Okafor from 5 January and start her onboarding")
    assert (task.status, task.waiting_for) == ("waiting", "drafts")
    first, second = _drafts(hrag, task)
    assert first.title == "New employee: Ngozi Okafor" and first.status == "pending"
    assert first.values["gender"] == "female" and first.values["branch_id"] == ""
    assert first.note and "Atlantis" in first.note
    assert first.values["nin"] == "" and first.proposed["nin"] == ""
    assert second.values["employee_id"] == "draft:1"
    assert hrag.db.scalars(select(Employee).where(Employee.first_name == "Ngozi")).first() is None

    with pytest.raises(PermissionDenied):
        work.confirm(hrag.db, hrag.actor("Bola"), first.id)
    with pytest.raises(NotFound):  # only the person who gave the task
        work.confirm(hrag.db, hrag.actor("Ada"), first.id)
    with pytest.raises(Conflict, match="Confirm draft 1"):
        work.confirm(hrag.db, hrag.actor("Chi"), second.id)
    assert second.status == "pending" and second.error and "draft 1" in second.error
    with pytest.raises(ValidationFailed):
        work.confirm(hrag.db, hrag.actor("Chi"), first.id, {"first_name": ""})
    assert first.status == "pending"

    work.confirm(
        hrag.db,
        hrag.actor("Chi"),
        first.id,
        {"first_name": "Ngozi", "personal_email": "ngozi@example.com", "nin": "12345678901"},
    )
    employee = hrag.db.scalars(select(Employee).where(Employee.first_name == "Ngozi")).one()
    assert employee.personal_email == "ngozi@example.com" and employee.phone == "0803 123 4567"
    assert employee.hire_date == clock.today().replace(year=2027, month=1, day=5)
    assert employee.nin_encrypted is not None  # stored encrypted, on the record only
    assert first.status == "confirmed" and first.link == f"/hr/people/{employee.id}"
    assert first.values["nin"] == ""  # what the person typed into a blank isn't kept
    audit = hrag.db.scalars(
        select(AuditLog).where(
            AuditLog.action == "agents.draft.confirm", AuditLog.entity_id == str(task.id)
        )
    ).one()
    assert audit.changes == {
        "draft": 1,
        "kind": "draft_new_employee",
        "edited": ["personal_email"],
        "filled": ["nin"],
    }
    result = work.confirm_all(hrag.db, hrag.actor("Chi"), task.id)
    assert (result.confirmed, result.stopped_at) == (1, None)
    assert hrag.db.scalars(select(Checklist).where(Checklist.employee_id == employee.id)).first()
    assert (task.status, task.waiting_for) == ("done", None)


def test_confirm_all_stops_at_the_first_problem(hrag: Ag) -> None:
    hrag.brain.turns = [
        looks("draft_employee_changes", employee_id="nonsense", phone="0809 000 0000"),
        looks(
            "draft_requisition",
            reason="Lekki enquiries are up.",
            title="Sales Executive",
            hiring_manager_id="Bola Test",
        ),
        says("Two drafts."),
    ]
    task = _run(hrag, "Change a phone and raise a requisition")
    result = work.confirm_all(hrag.db, hrag.actor("Chi"), task.id)
    first, second = _drafts(hrag, task)
    assert result.confirmed == 0 and result.stopped_at is not None
    assert result.stopped_at.id == first.id and first.error
    assert second.status == "pending"
    work.discard(hrag.db, hrag.actor("Chi"), first.id)
    with pytest.raises(Conflict):
        work.discard(hrag.db, hrag.actor("Chi"), first.id)
    work.confirm(hrag.db, hrag.actor("Chi"), second.id)
    requisition = hrag.db.scalars(select(JobRequisition)).one()
    assert requisition.status == "submitted" and requisition.title == "Sales Executive"
    assert second.link == f"/hr/recruitment/requisitions/{requisition.id}"
    assert task.status == "done"


def test_expiry_and_cancelling_discard_drafts(hrag: Ag) -> None:
    hrag.brain.turns = [
        looks("draft_requisition", reason="More sales staff.", title="Rep"),
        says("Done."),
    ]
    task = _run(hrag, "Raise a requisition")
    [draft] = _drafts(hrag, task)
    assert work.expire_due(hrag.db) == 0
    draft.created_at = clock.now() - timedelta(days=15)
    assert work.expire_due(hrag.db) == 1
    assert draft.status == "expired" and task.status == "done"

    hrag.brain.turns = [
        looks("draft_requisition", reason="Another.", title="Rep 2", hiring_manager_id="Bola"),
        says("Done."),
    ]
    other = _run(hrag, "Raise another")
    work.cancel(hrag.db, hrag.actor("Chi"), other.id)
    assert [d.status for d in _drafts(hrag, other)] == ["discarded"]


def test_more_work_while_drafts_wait(hrag: Ag) -> None:
    hrag.brain.turns = [
        looks("draft_requisition", reason="Growth.", title="Rep", hiring_manager_id="Bola"),
        says("Drafted."),
    ]
    task = _run(hrag, "Raise a requisition")
    hrag.brain.turns = [says("It's for the Lekki branch.")]
    work.reply(hrag.db, hrag.actor("Chi"), task.id, "Which branch is it for?")
    run.settle(hrag.db, task.id)
    assert (task.status, task.waiting_for) == ("waiting", "drafts")
    assert [d.status for d in _drafts(hrag, task)] == ["pending"]


def test_the_agent_suggests_rather_than_asks(hrag: Ag) -> None:
    hrag.db.add(Department(code="IT", name="IT"))
    hrag.db.flush()
    hrag.brain.turns = [
        looks(
            "draft_requisition",
            new_title="DevOps Engineer",
            department_id="IT",
            reason="Run our servers and deployments.",
            budget_min="20000",
            budget_max="20000",
            hiring_manager_id="Bola",
            suggested=["department_id", "hiring_manager_id", "openings", "nonsense"],
        ),
        says("Drafted a requisition for a new DevOps Engineer position. I suggested IT and Bola."),
    ]
    task = _run(hrag, "Create a devops position with 20,000 naira salary")
    system = hrag.brain.calls[0]["system"]
    assert "Prefer suggesting to asking" in system and "ask everything you need in one" in system
    [draft] = _drafts(hrag, task)
    assert draft.title == "Requisition: DevOps Engineer (new position)"
    assert draft.suggested == ["department_id", "hiring_manager_id"]  # filled ones only
    assert draft.values["department_id"] and draft.values["hiring_manager_id"]
    work.confirm(hrag.db, hrag.actor("Chi"), draft.id)
    requisition = hrag.db.scalars(select(JobRequisition)).one()
    assert (requisition.kind, requisition.new_title, requisition.status) == (
        "new",
        "DevOps Engineer",
        "submitted",
    )
    assert requisition.budget_min == requisition.budget_max == 20000
