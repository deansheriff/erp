"""Offers and hiring (ADR 0040, 17e): drafting with its checks, approval by an HR Manager
who didn't draft it, the letter and its email, the candidate's private link, accepting
(the hire: employee, position, onboarding, CV, invite on the start date), declining,
expiry and extending."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.models import User
from app.mail.models import MailOutbox
from app.modules.hr.models import Checklist, Employee, EmployeeDocument
from app.modules.inbox import approvals
from app.modules.recruitment import common, offers, pipeline
from app.modules.recruitment.models import Application, Job, Offer
from app.modules.recruitment.offers import OfferInput
from app.notifications.models import Notification
from app.org.models import PositionAssignment
from tests.hr.conftest import add_templates
from tests.hr.test_processes import _mail_ready
from tests.recruitment.conftest import Rec
from tests.recruitment.test_careers import _apply, _published

pytestmark = pytest.mark.db


def _setup(rec: Rec) -> Application:
    job = _published(rec)
    _apply(rec, job)
    return rec.db.scalars(select(Application)).one()


def _input(rec: Rec, *, days: int = 30, **kw: str) -> OfferInput:
    values: dict[str, object] = {
        "position_id": str(rec.accounts_officer),
        "start_date": clock.today() + timedelta(days=days),
        "salary": "450,000",
        "probation_months": "6",
        "work_email": "ngozi.eze@adeyemiholdings.ng",
        "expiry_days": "7",
        "terms": "Transport allowance of ₦30,000 a month.",
    }
    values.update(kw)
    return OfferInput(**values)  # type: ignore[arg-type]


def _sent(rec: Rec, app: Application, *, days: int = 30) -> Offer:
    offer_id = offers.save(
        rec.db, rec.actor("Dayo"), app.id, None, _input(rec, days=days), submit=True
    )
    offers.decide(rec.db, rec.actor("Chi"), offer_id, approve=True, note="")
    offer = rec.db.get(Offer, offer_id)
    assert offer is not None
    return offer


def _titles(rec: Rec, who: str) -> list[str]:
    return list(
        rec.db.scalars(
            select(Notification.title).where(Notification.user_id == rec.hr.org.users[who])
        )
    )


def test_drafting_checks_the_offer(rec: Rec) -> None:
    app = _setup(rec)
    with pytest.raises(PermissionDenied):  # a line manager can't draft offers
        offers.save(rec.db, rec.actor("Bola"), app.id, None, _input(rec), submit=False)
    for bad, key in (
        (_input(rec, days=-1), "start_date"),
        (_input(rec, salary="lots"), "salary"),
        (_input(rec, salary=""), "salary"),
        (_input(rec, probation_months="30"), "probation_months"),
        (_input(rec, expiry_days="0"), "expiry_days"),
        (_input(rec, work_email="ngozi"), "work_email"),
        (_input(rec, work_email="Bola@AdeyemiHoldings.ng"), "work_email"),  # already taken
        (_input(rec, position_id=str(rec.hr_assistant)), "position_id"),  # not the job's
    ):
        with pytest.raises(ValidationFailed) as exc:
            offers.save(rec.db, rec.actor("Dayo"), app.id, None, bad, submit=False)
        assert key in (exc.value.field_errors or {}), key
    defaults = offers.defaults(rec.db, rec.actor("Dayo"), app.id)
    assert defaults["position_id"] == str(rec.accounts_officer)
    assert defaults["probation_months"] == "6" and defaults["expiry_days"] == "7"
    offer_id = offers.save(rec.db, rec.actor("Dayo"), app.id, None, _input(rec), submit=False)
    offer = rec.db.get(Offer, offer_id)
    assert offer is not None and offer.status == "draft" and offer.number == "OFF-00001"
    with pytest.raises(Conflict, match="already has an offer"):
        offers.save(rec.db, rec.actor("Dayo"), app.id, None, _input(rec), submit=False)
    assert offers.waiting(rec.db, rec.actor("Chi")) == []  # a draft isn't waiting


def test_an_hr_manager_who_didnt_draft_it_approves(rec: Rec) -> None:
    app = _setup(rec)
    offer_id = offers.save(rec.db, rec.actor("Chi"), app.id, None, _input(rec), submit=True)
    assert "Offer for Ngozi Eze" in _titles(rec, "Ada")
    assert "Offer for Ngozi Eze" not in _titles(rec, "Chi")
    assert offers.waiting(rec.db, rec.actor("Chi")) == []
    with pytest.raises(PermissionDenied):
        offers.decide(rec.db, rec.actor("Chi"), offer_id, approve=True, note="")
    with pytest.raises(PermissionDenied):  # HR Officers draft, they don't approve
        offers.decide(rec.db, rec.actor("Dayo"), offer_id, approve=True, note="")
    v = offers.get(rec.db, rec.actor("Chi"), offer_id)
    assert v.own_waiting and not v.can_decide and not v.can_edit
    assert "Dear Ngozi Eze" in v.letter and "₦450,000.00" in v.letter  # the preview
    with pytest.raises(ValidationFailed):  # sending back needs a note
        offers.decide(rec.db, rec.actor("Ada"), offer_id, approve=False, note=" ")
    offers.decide(rec.db, rec.actor("Ada"), offer_id, approve=False, note="Start on a Monday.")
    offer = rec.db.get(Offer, offer_id)
    assert offer is not None and offer.status == "returned"
    assert "Offer OFF-00001 was sent back" in _titles(rec, "Chi")
    assert offers.get(rec.db, rec.actor("Chi"), offer_id).can_edit
    offers.save(rec.db, rec.actor("Chi"), app.id, offer_id, _input(rec, days=31), submit=True)
    items = [i for i in approvals.waiting_for(rec.db, rec.actor("Ada")) if i.kind == "offer"]
    assert [(i.person, i.link) for i in items] == [
        ("Ngozi Eze", f"/hr/recruitment/offers/{offer_id}")
    ]
    detail = approvals.detail(rec.db, rec.actor("Ada"), "offer", offer_id)
    assert detail.can_decide and detail.decisions == ("approve", "return")
    approvals.decide(rec.db, rec.actor("Ada"), "offer", offer_id, decision="approve", note="")
    assert offer.status == "sent" and offer.letter and offer.expires_at is not None
    assert app.stage == "offer" and app.status == "active"


def test_approving_emails_the_letter_and_a_private_link(rec: Rec) -> None:
    app = _setup(rec)
    offer = _sent(rec, app)
    mail = rec.db.scalars(
        select(MailOutbox).where(MailOutbox.template == "recruitment_offer")
    ).one()
    assert mail.to_address == "ngozi@example.com"
    assert mail.subject.startswith("Your offer for Accounts Officer at ")
    assert mail.attachment_name == "offer-OFF-00001.pdf"
    assert (mail.attachment_data or b"").startswith(b"%PDF")
    token = offers.offer_token(offer.id)
    assert f"/careers/offer/{token}" in mail.body_text
    view = offers.for_candidate(rec.db, token)
    assert view.open and view.first_name == "Ngozi" and view.job_title == "Accounts Officer"
    with pytest.raises(NotFound):
        offers.for_candidate(rec.db, token[:-1] + ("0" if token[-1] != "0" else "1"))
    # A change to the template never alters a letter already sent.
    fixed = offer.letter
    common.settings(rec.db).offer_letter = "Something else entirely"
    assert offers.get(rec.db, rec.actor("Dayo"), offer.id).letter == fixed


def test_accepting_makes_the_hire(rec: Rec) -> None:
    add_templates(rec.db, rec.hr)
    app = _setup(rec)
    offer = _sent(rec, app)
    token = offers.offer_token(offer.id)
    view = offers.answer(rec.db, token, accept=True, note="Thank you!")
    assert view.offer.status == "accepted" and not view.open
    assert app.status == "hired" and app.stage == "hired"
    employee = rec.db.get(Employee, offer.employee_id)
    assert employee is not None
    assert (employee.first_name, employee.last_name) == ("Ngozi", "Eze")
    assert employee.work_email == "ngozi.eze@adeyemiholdings.ng"
    assert employee.personal_email == "ngozi@example.com"
    assert employee.hire_date == offer.start_date and employee.probation_end is not None
    assert employee.user_id is None  # the invite waits for the start date
    assignment = rec.db.scalars(
        select(PositionAssignment).where(PositionAssignment.employee_id == employee.id)
    ).one()
    assert assignment.position_id == rec.accounts_officer
    assert assignment.start_date == offer.start_date
    assert rec.db.scalars(
        select(Checklist).where(
            Checklist.employee_id == employee.id, Checklist.kind == "onboarding"
        )
    ).first()
    cv = rec.db.scalars(
        select(EmployeeDocument).where(EmployeeDocument.employee_id == employee.id)
    ).one()
    assert cv.title == "CV (from their application)"
    assert offer.hire_problems == []
    assert "Ngozi Eze accepted the offer for Accounts Officer" in _titles(rec, "Dayo")
    assert "Ngozi Eze accepted the offer for Accounts Officer" in _titles(rec, "Bola")
    assert "Every opening for Accounts Officer is filled" in _titles(rec, "Dayo")
    # Answering again does nothing.
    assert offers.answer(rec.db, token, accept=False, note="").offer.status == "accepted"
    assert offers.invite_due(rec.db) == 0  # not their start date yet


def test_the_invite_goes_on_the_start_date(rec: Rec) -> None:
    app = _setup(rec)
    offer = _sent(rec, app, days=0)
    offers.answer(rec.db, offers.offer_token(offer.id), accept=True, note="")
    assert offer.hire_problems  # no onboarding template in this organisation
    assert offers.invite_due(rec.db) == 0  # mail isn't set up: shown, and tried again
    assert any(p.startswith("Invite not sent: Set up mail") for p in offer.hire_problems)
    assert offer.invited_at is None
    _mail_ready(rec.hr)
    assert offers.invite_due(rec.db) == 1
    assert not any(p.startswith("Invite ") for p in offer.hire_problems)
    employee = rec.db.get(Employee, offer.employee_id)
    assert employee is not None and employee.user_id is not None
    user = rec.db.get(User, employee.user_id)
    assert user is not None and user.email == "ngozi.eze@adeyemiholdings.ng"
    assert offer.invited_at is not None
    assert offers.invite_due(rec.db) == 0


def test_a_taken_work_email_doesnt_stop_the_hire(rec: Rec) -> None:
    app = _setup(rec)
    offer = _sent(rec, app)
    offer.work_email = "bola@adeyemiholdings.ng"  # taken after the offer was drafted
    offers.answer(rec.db, offers.offer_token(offer.id), accept=True, note="")
    employee = rec.db.get(Employee, offer.employee_id)
    assert employee is not None and employee.work_email is None
    assert any("Work email not set" in p for p in offer.hire_problems)


def test_declining_withdraws_the_candidate(rec: Rec) -> None:
    app = _setup(rec)
    offer = _sent(rec, app)
    offers.answer(rec.db, offers.offer_token(offer.id), accept=False, note="Took another role.")
    assert offer.status == "declined" and offer.employee_id is None
    assert app.status == "withdrawn" and app.withdrawn_note == "Took another role."
    history = pipeline.candidate(rec.db, rec.actor("Dayo"), app.id).history
    assert any(h.change.reason == offers.DECLINED for h in history)
    assert "Ngozi Eze declined the offer for Accounts Officer" in _titles(rec, "Dayo")
    assert rec.db.scalars(select(Employee).where(Employee.first_name == "Ngozi")).first() is None


def test_expiry_and_extending(rec: Rec) -> None:
    app = _setup(rec)
    offer = _sent(rec, app)
    token = offers.offer_token(offer.id)
    offer.expires_at = clock.now() - timedelta(minutes=1)
    assert offers.expire_due(rec.db) == 1
    assert offer.status == "expired" and not offers.for_candidate(rec.db, token).open
    assert offers.answer(rec.db, token, accept=True, note="").offer.status == "expired"
    assert app.status == "active"
    assert "Offer OFF-00001 expired unanswered" in _titles(rec, "Dayo")
    with pytest.raises(ValidationFailed):
        offers.extend(rec.db, rec.actor("Dayo"), offer.id, "0")
    with pytest.raises(PermissionDenied):
        offers.extend(rec.db, rec.actor("Bola"), offer.id, "5")
    offers.extend(rec.db, rec.actor("Dayo"), offer.id, "5")
    assert offer.status == "sent" and offers.for_candidate(rec.db, token).open
    extended = rec.db.scalars(
        select(MailOutbox)
        .where(MailOutbox.template == "recruitment_offer")
        .order_by(MailOutbox.id.desc())
    ).first()
    assert extended is not None and extended.subject.startswith("More time to answer")


def test_a_closed_candidate_cant_get_an_offer(rec: Rec) -> None:
    app = _setup(rec)
    pipeline.move(rec.db, rec.actor("Dayo"), app.id, to="withdrawn", reason="Moved abroad")
    with pytest.raises(Conflict):
        offers.save(rec.db, rec.actor("Dayo"), app.id, None, _input(rec), submit=False)
    job = rec.db.get(Job, app.job_id)
    assert job is not None
    assert [p for p, _ in offers.position_choices(rec.db, job)] == [rec.accounts_officer]


def test_a_rejected_candidate_cant_accept(rec: Rec) -> None:
    app = _setup(rec)
    offer = _sent(rec, app)
    pipeline.move(rec.db, rec.actor("Dayo"), app.id, to="withdrawn", reason="Changed plans")
    token = offers.offer_token(offer.id)
    assert not offers.for_candidate(rec.db, token).open
    assert offers.answer(rec.db, token, accept=True, note="").offer.status == "sent"
    assert offer.employee_id is None and app.status == "withdrawn"
