"""Requisitions (ADR 0040, 17a): who may raise for which positions, approving and
rejecting (never your own), new positions created on approval, the inbox and the lists."""

import pytest
from sqlalchemy import select

from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.modules.inbox import approvals
from app.modules.recruitment import requisitions
from app.modules.recruitment.models import JobRequisition
from app.modules.recruitment.requisitions import RequisitionInput
from app.notifications.models import Notification
from app.org import service as org
from tests.recruitment.conftest import Rec

pytestmark = pytest.mark.db


def _errors(exc: pytest.ExceptionInfo[ValidationFailed]) -> dict[str, str]:
    return exc.value.field_errors or {}


def test_a_line_manager_raises_for_a_vacancy_in_their_team(rec: Rec) -> None:
    rid = rec.raise_for("Bola", rec.accounts_officer, openings="2", budget_min="300000")
    row = rec.db.get(JobRequisition, rid)
    assert row is not None
    assert row.number == "REQ-00001" and row.status == "submitted" and row.openings == 2
    assert row.title == "Accounts Officer" and row.department_id == rec.hr.org.departments["FIN"]
    assert row.budget_min is None  # a line manager can't set the HR-only budget

    with pytest.raises(ValidationFailed) as exc:
        rec.raise_for("Bola", rec.hr_assistant)
    assert _errors(exc)["position_id"] == "Choose a position in your team."
    with pytest.raises(ValidationFailed) as exc:  # filled, not vacant
        rec.raise_for("Bola", rec.position("Accountant"))
    assert "position_id" in _errors(exc)
    with pytest.raises(PermissionDenied):  # standalone is HR's
        requisitions.save(
            rec.db,
            rec.actor("Bola"),
            None,
            RequisitionInput(kind="standalone", title="General applications", reason="x"),
            submit=True,
        )
    with pytest.raises(PermissionDenied):  # Efe can't raise at all
        rec.raise_for("Efe", rec.accounts_officer)


def test_a_draft_needs_no_reason_but_sending_does(rec: Rec) -> None:
    data = RequisitionInput(
        kind="existing",
        position_id=str(rec.accounts_officer),
        hiring_manager_id=str(rec.employee("Bola")),
    )
    rid = requisitions.save(rec.db, rec.actor("Bola"), None, data, submit=False)
    assert rec.db.get(JobRequisition, rid).status == "draft"  # type: ignore[union-attr]
    with pytest.raises(ValidationFailed) as exc:
        requisitions.save(rec.db, rec.actor("Bola"), rid, data, submit=True)
    assert "reason" in _errors(exc)
    with pytest.raises(NotFound):  # someone else's draft
        requisitions.save(rec.db, rec.actor("Chi"), rid, data, submit=False)
    requisitions.cancel(rec.db, rec.actor("Bola"), rid)
    assert rec.db.get(JobRequisition, rid).status == "cancelled"  # type: ignore[union-attr]


def test_approving_and_rejecting(rec: Rec) -> None:
    rid = rec.raise_for("Bola", rec.accounts_officer)
    with pytest.raises(PermissionDenied):  # a line manager doesn't approve
        requisitions.decide(rec.db, rec.actor("Bola"), rid, approve=True, note="")
    with pytest.raises(ValidationFailed):  # rejecting needs a note
        requisitions.decide(rec.db, rec.actor("Chi"), rid, approve=False, note="")
    requisitions.decide(rec.db, rec.actor("Chi"), rid, approve=True, note="Budgeted for Q1")
    row = rec.db.get(JobRequisition, rid)
    assert row is not None and row.status == "approved" and row.decision_note == "Budgeted for Q1"
    with pytest.raises(Conflict):
        requisitions.decide(rec.db, rec.actor("Ada"), rid, approve=False, note="Late")
    told = rec.db.scalars(
        select(Notification).where(
            Notification.user_id == rec.hr.org.users["Bola"], Notification.kind == "decision"
        )
    ).all()
    assert [n.title for n in told] == ["Your requisition REQ-00001 was approved"]


def test_nobody_approves_their_own(rec: Rec) -> None:
    rid = rec.raise_for("Chi", rec.hr_assistant, budget_min="250,000", budget_max="350000")
    row = rec.db.get(JobRequisition, rid)
    assert row is not None and row.budget_max == 350000  # HR sets the budget
    view = requisitions.get(rec.db, rec.actor("Chi"), rid)
    assert view.own_waiting and not view.can_decide
    with pytest.raises(PermissionDenied):
        requisitions.decide(rec.db, rec.actor("Chi"), rid, approve=True, note="")
    assert requisitions.get(rec.db, rec.actor("Ada"), rid).can_decide
    requisitions.decide(rec.db, rec.actor("Ada"), rid, approve=True, note="")


def test_a_new_position_is_created_on_approval(rec: Rec) -> None:
    data = RequisitionInput(
        kind="new",
        new_title="Credit Controller",
        department_id=str(rec.hr.org.departments["FIN"]),
        branch_id=str(rec.branch),
        parent_id=str(rec.position("Finance Manager")),
        hiring_manager_id=str(rec.employee("Bola")),
        reason="Collections are three weeks behind.",
    )
    rid = requisitions.save(rec.db, rec.actor("Bola"), None, data, submit=True)
    with pytest.raises(ValidationFailed) as exc:  # reporting outside Bola's team
        requisitions.save(
            rec.db,
            rec.actor("Bola"),
            None,
            RequisitionInput(
                kind="new",
                new_title="Recruiter",
                department_id=str(rec.hr.org.departments["HR"]),
                parent_id=str(rec.position("Head of HR")),
                hiring_manager_id=str(rec.employee("Bola")),
                reason="x",
            ),
            submit=True,
        )
    assert "parent_id" in _errors(exc)
    before = org.vacant_positions(rec.db)
    requisitions.decide(rec.db, rec.actor("Chi"), rid, approve=True, note="")
    row = rec.db.get(JobRequisition, rid)
    assert row is not None and row.position_id is not None
    assert org.vacant_positions(rec.db) - before == {row.position_id}
    detail = org.position_detail(rec.db, row.position_id)
    assert detail.node.title == "Credit Controller" and detail.branch_id == rec.branch
    assert detail.node.parent_id == rec.position("Finance Manager")


def test_a_position_filled_meanwhile_cant_be_approved(rec: Rec) -> None:
    rid = rec.raise_for("Bola", rec.accounts_officer)
    rec.hr.org.positions["Accounts Officer"] = rec.accounts_officer
    rec.hr.org.assign("Femi", "Accounts Officer", "acting")
    with pytest.raises(Conflict):
        requisitions.decide(rec.db, rec.actor("Chi"), rid, approve=True, note="")


def test_requisitions_wait_in_the_approvers_inbox(rec: Rec) -> None:
    rid = rec.raise_for("Bola", rec.accounts_officer)
    waiting = approvals.waiting_for(rec.db, rec.actor("Chi"))
    assert [(w.kind, w.id, w.person) for w in waiting if w.kind == "requisition"] == [
        ("requisition", rid, "Bola Test")
    ]
    assert not [
        w for w in approvals.waiting_for(rec.db, rec.actor("Bola")) if w.kind == "requisition"
    ]
    detail = approvals.detail(rec.db, rec.actor("Chi"), "requisition", rid)
    assert detail.can_decide and ("Openings", "1") in detail.facts
    approvals.decide(rec.db, rec.actor("Chi"), "requisition", rid, decision="approve", note="")
    assert rec.db.get(JobRequisition, rid).status == "approved"  # type: ignore[union-attr]
    told = rec.db.scalars(select(Notification.user_id).where(Notification.kind == "approval")).all()
    assert set(told) == {rec.hr.org.users["Chi"], rec.hr.org.users["Ada"]}


def test_who_sees_which_requisitions(rec: Rec) -> None:
    mine = rec.raise_for("Bola", rec.accounts_officer)
    theirs = rec.raise_for("Chi", rec.hr_assistant)
    bola = {r.req.id for r in requisitions.list_requisitions(rec.db, rec.actor("Bola"), tab="all")}
    dayo = {r.req.id for r in requisitions.list_requisitions(rec.db, rec.actor("Dayo"), tab="all")}
    assert bola == {mine} and dayo == {mine, theirs}
    with pytest.raises(NotFound):  # not Bola's to see
        requisitions.get(rec.db, rec.actor("Bola"), theirs)
    tiles = {t["label"]: t["value"] for t in requisitions.summary(rec.db, rec.actor("Dayo"))}
    assert tiles["Open requisitions"] == 2 and tiles["Approved this month"] == 0
