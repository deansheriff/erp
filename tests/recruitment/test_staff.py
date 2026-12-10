"""Employees applying (ADR 0040, 17f): who may, what they see, applying with their HR
record, knock-outs, a simple status, withdrawing, and an internal hire moving to the new
position when they accept."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.modules.hr.models import Employee, EmployeeExit
from app.modules.recruitment import jobs, offers, pipeline, staff
from app.modules.recruitment.careers import Upload
from app.modules.recruitment.models import Application, Job
from app.modules.recruitment.offers import OfferInput
from app.modules.recruitment.staff import StaffApplyInput
from app.notifications.models import Notification
from app.org.models import PositionAssignment
from tests.recruitment.conftest import Rec
from tests.recruitment.test_careers import PDF, _published

pytestmark = pytest.mark.db


def _answers(rec: Rec, job: Job, years: str = "4", lagos: str = "yes") -> dict[str, str]:
    qs = jobs.get(rec.db, rec.actor("Dayo"), job.id).questions
    return {str(qs[0].id): years, str(qs[1].id): lagos, str(qs[2].id): ""}


def _apply(rec: Rec, job: Job, who: str = "Efe", **kw: str) -> Application:
    data = StaffApplyInput(
        answers=_answers(rec, job, kw.get("years", "4"), kw.get("lagos", "yes")),
        note=kw.get("note", "I'd like to grow into this."),
        cv=Upload("efe-cv.pdf", "application/pdf", PDF) if kw.get("cv") else None,
    )
    app_id = staff.apply(rec.db, rec.actor(who), job.id, data)
    row = rec.db.get(Application, app_id)
    assert row is not None
    return row


def test_employees_see_open_jobs_including_internal_ones(rec: Rec) -> None:
    public = _published(rec)
    internal = _published(rec, title="Treasury Analyst", internal_only=True)
    titles = [j.job.title for j in staff.open_jobs(rec.db, rec.actor("Efe"))]
    assert set(titles) == {public.title, internal.title}
    assert [j.job.title for j in staff.open_jobs(rec.db, rec.actor("Efe"), search="treas")] == [
        "Treasury Analyst"
    ]
    internal.closing_date = clock.today() - timedelta(days=1)
    assert [j.job.title for j in staff.open_jobs(rec.db, rec.actor("Efe"))] == [public.title]
    with pytest.raises(NotFound):
        staff.posting(rec.db, rec.actor("Efe"), internal.id)


def test_applying_uses_their_record_and_tells_only_the_hiring_manager(rec: Rec) -> None:
    job = _published(rec)
    p = staff.posting(rec.db, rec.actor("Efe"), job.id)
    assert p.me.position == "Accountant — Finance" and not p.is_hiring_manager
    with pytest.raises(ValidationFailed) as exc:
        _apply(rec, job, years="")
    assert any(k.startswith("q_") for k in exc.value.field_errors or {})
    row = _apply(rec, job, cv="yes")
    assert (row.first_name, row.last_name, row.source) == ("Efe", "Test", "internal")
    assert row.employee_id == rec.employee("Efe") and row.status == "active"
    assert (
        row.email == "efe@adeyemiholdings.ng" and row.cover_letter == "I'd like to grow into this."
    )
    assert row.cv_file_id is not None
    told = rec.db.scalars(
        select(Notification.user_id).where(Notification.entity_id == str(row.id))
    ).all()
    assert told == [rec.hr.org.users["Bola"]]  # the hiring manager, nobody else
    with pytest.raises(Conflict, match="already applied"):
        _apply(rec, job)
    with pytest.raises(Conflict, match="hiring manager"):
        _apply(rec, job, who="Bola")
    assert [m.status for m in staff.mine(rec.db, rec.actor("Efe"))] == ["applied"]


def test_a_knock_out_answer_is_not_progressed(rec: Rec) -> None:
    job = _published(rec)
    row = _apply(rec, job, lagos="no")
    assert row.status == "rejected"
    mine = staff.mine(rec.db, rec.actor("Efe"))
    assert [(m.status, m.can_withdraw) for m in mine] == [("not_progressed", False)]


def test_people_leaving_cant_apply(rec: Rec) -> None:
    job = _published(rec)
    efe = rec.db.get(Employee, rec.employee("Efe"))
    assert efe is not None
    rec.db.add(
        EmployeeExit(
            employee_id=efe.id,
            kind="resignation",
            reason="Moving abroad",
            notice_date=clock.today(),
            last_working_day=clock.today() + timedelta(days=30),
            status="scheduled",
        )
    )
    rec.db.flush()
    with pytest.raises(PermissionDenied):
        staff.open_jobs(rec.db, rec.actor("Efe"))
    with pytest.raises(PermissionDenied):
        _apply(rec, job)


def test_the_simple_status_and_withdrawing(rec: Rec) -> None:
    job = _published(rec)
    row = _apply(rec, job)
    pipeline.move(rec.db, rec.actor("Dayo"), row.id, to="screening")
    [m] = staff.mine(rec.db, rec.actor("Efe"))
    assert m.status == "in_progress" and m.can_withdraw
    with pytest.raises(NotFound):  # only their own
        staff.withdraw(rec.db, rec.actor("Femi"), row.id)
    staff.withdraw(rec.db, rec.actor("Efe"), row.id)
    assert row.status == "withdrawn"
    with pytest.raises(Conflict):
        staff.withdraw(rec.db, rec.actor("Efe"), row.id)


def test_an_internal_hire_moves_to_the_new_position(rec: Rec) -> None:
    job = _published(rec)
    row = _apply(rec, job)
    defaults = offers.defaults(rec.db, rec.actor("Dayo"), row.id)
    assert defaults["work_email"] == "efe@adeyemiholdings.ng"
    start = clock.today() + timedelta(days=14)
    offer_id = offers.save(
        rec.db,
        rec.actor("Dayo"),
        row.id,
        None,
        OfferInput(
            position_id=str(rec.accounts_officer),
            start_date=start,
            salary="500000",
            probation_months="0",
            work_email="ignored@example.com",  # they keep their own
            expiry_days="7",
            terms="",
        ),
        submit=True,
    )
    offers.decide(rec.db, rec.actor("Chi"), offer_id, approve=True, note="")
    offer = offers.get(rec.db, rec.actor("Dayo"), offer_id).offer
    assert offer.work_email == "efe@adeyemiholdings.ng"
    employees = rec.db.scalars(select(Employee.id)).all()
    view = offers.answer(rec.db, offers.offer_token(offer_id), accept=True, note="")
    assert view.internal and offer.status == "accepted"
    assert rec.db.scalars(select(Employee.id)).all() == employees  # nobody new
    assert offer.employee_id == rec.employee("Efe") and offer.invited_at is not None
    held = {
        a.position_id: a
        for a in rec.db.scalars(
            select(PositionAssignment).where(PositionAssignment.employee_id == rec.employee("Efe"))
        )
    }
    assert held[rec.position("Accountant")].end_date == start - timedelta(days=1)
    assert held[rec.accounts_officer].start_date == start
    assert any(p.startswith("Apply the new pay (₦500,000.00") for p in offer.hire_problems)
    assert row.status == "hired"
