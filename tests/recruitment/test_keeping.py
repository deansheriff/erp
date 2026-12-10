"""Keeping and erasing candidates' data (ADR 0040, 17f), and the report that still counts
them: erasing on request, what goes and what stays, the nightly clean-up after the
keeping period, and the report's numbers."""

from datetime import date, timedelta

import pytest
from sqlalchemy import func, select

from app.audit.models import AuditLog
from app.core import clock
from app.core.errors import Conflict, PermissionDenied
from app.files.models import FileLink, StoredFile
from app.mail.models import MailOutbox
from app.modules.recruitment import jobs, keeping, offers, pipeline, reports
from app.modules.recruitment.models import (
    Application,
    ApplicationAnswer,
    ApplicationCount,
    Job,
    StageChange,
)
from app.notifications.models import Notification
from tests.recruitment.conftest import Rec
from tests.recruitment.test_careers import _apply, _published
from tests.recruitment.test_offers import _sent

pytestmark = pytest.mark.db


def _setup(rec: Rec, **apply: object) -> tuple[Job, Application]:
    job = _published(rec)
    _apply(rec, job, **apply)
    row = rec.db.scalars(select(Application).order_by(Application.created_at.desc())).first()
    assert row is not None
    return job, row


def _count(rec: Rec, model: type, **where: object) -> int:
    query = select(func.count()).select_from(model)
    for key, value in where.items():
        query = query.where(getattr(model, key) == value)
    return rec.db.scalar(query) or 0


def test_erasing_on_request(rec: Rec) -> None:
    job, row = _setup(rec)
    pipeline.add_note(rec.db, rec.actor("Dayo"), row.id, "Strong on reconciliations.")
    pipeline.move(rec.db, rec.actor("Dayo"), row.id, to="rejected", reason="Position filled")
    rec.db.add(
        MailOutbox(
            to_address=row.email,
            subject="Your application",
            body_text="…",
            body_html="…",
            template="recruitment_rejection",
        )
    )
    rec.db.flush()
    cv = row.cv_file_id
    assert cv is not None
    with pytest.raises(PermissionDenied):
        keeping.erase(rec.db, rec.actor("Bola"), row.id)
    keeping.erase(rec.db, rec.actor("Dayo"), row.id)
    assert rec.db.get(Application, row.id) is None
    assert _count(rec, ApplicationAnswer) == 0 and _count(rec, StageChange) == 0
    assert _count(rec, FileLink, entity_id=str(row.id)) == 0
    stored = rec.db.get(StoredFile, cv)
    assert stored is not None and stored.status == "deleted"
    assert _count(rec, Notification, entity_id=str(row.id)) == 0
    assert _count(rec, MailOutbox, to_address=row.email) == 0
    [left] = rec.db.scalars(select(ApplicationCount)).all()
    assert (left.job_id, left.status, left.why, left.source) == (
        job.id,
        "rejected",
        "request",
        "careers",
    )
    audit = rec.db.scalars(
        select(AuditLog).where(
            AuditLog.action == "recruitment.applicant.erase", AuditLog.entity_id == str(job.id)
        )
    ).one()  # on the job, with nothing erased in it
    assert not audit.changes


def test_an_open_offer_blocks_erasing_and_a_hires_cv_stays(rec: Rec) -> None:
    _, row = _setup(rec)
    offer = _sent(rec, row)
    with pytest.raises(Conflict, match="offer"):
        keeping.erase(rec.db, rec.actor("Dayo"), row.id)
    offers.answer(rec.db, offers.offer_token(offer.id), accept=True, note="")
    cv = row.cv_file_id
    employee = offer.employee_id
    keeping.erase(rec.db, rec.actor("Dayo"), row.id)
    stored = rec.db.get(StoredFile, cv)
    assert stored is not None and stored.status != "deleted"  # still on their HR record
    assert _count(rec, FileLink, file_id=cv, entity_id=str(employee)) == 1
    [left] = rec.db.scalars(select(ApplicationCount)).all()
    assert left.status == "hired" and left.offered and left.hired_at is not None


def test_the_nightly_clean_up_keeps_the_talent_pool_longer(rec: Rec) -> None:
    job, short = _setup(rec)  # talent pool: yes
    short.talent_pool = False
    _apply(rec, job, email="tunde@example.com", first_name="Tunde")
    pool = rec.db.scalars(select(Application).where(Application.email == "tunde@example.com")).one()
    assert pool.talent_pool
    jobs.close(rec.db, rec.actor("Dayo"), job.id)
    assert keeping.clean_up_due(rec.db) == 0  # just closed
    job.closed_at = clock.now() - timedelta(days=200)  # past 6 months, not 12
    assert keeping.clean_up_due(rec.db) == 1
    assert rec.db.get(Application, short.id) is None and rec.db.get(Application, pool.id)
    job.closed_at = clock.now() - timedelta(days=400)
    assert keeping.clean_up_due(rec.db) == 1
    assert {c.why for c in rec.db.scalars(select(ApplicationCount))} == {"kept"}


def test_the_report_counts_everyone_who_applied(rec: Rec) -> None:
    job, hired = _setup(rec)
    offer = _sent(rec, hired)
    offers.answer(rec.db, offers.offer_token(offer.id), accept=True, note="")
    _apply(rec, job, email="tunde@example.com", first_name="Tunde")
    _apply(rec, job, email="kemi@example.com", first_name="Kemi")
    kemi = rec.db.scalars(select(Application).where(Application.email == "kemi@example.com")).one()
    keeping.erase(rec.db, rec.actor("Dayo"), kemi.id)
    with pytest.raises(PermissionDenied):
        reports.build(rec.db, rec.actor("Bola"), clock.today(), clock.today())
    first, last = reports.period_dates("this_quarter", None, None)
    r = reports.build(rec.db, rec.actor("Dayo"), first, last)
    t = r.total
    assert (t.applications, t.offered, t.hired, t.acceptance) == (3, 1, 1, 100)
    assert t.average_days == 0 and r.erased == 1
    assert r.by_source == {"careers": 3, "internal": 0}
    assert [j.job.id for j in r.jobs] == [job.id]
    csv = reports.to_csv(r)
    assert csv.splitlines()[0].startswith("Job,Status,Applications")
    assert "Total,,3,0,0,1,1,0.0" in csv
    empty = reports.build(rec.db, rec.actor("Dayo"), date(2020, 1, 1), date(2020, 3, 31))
    assert empty.total.applications == 0 and empty.jobs == []


def test_periods() -> None:
    start, end = reports.period_dates("custom", date(2026, 1, 1), date(2026, 2, 1))
    assert (start, end) == (date(2026, 1, 1), date(2026, 2, 1))
    start, _ = reports.period_dates("custom", date(2026, 3, 1), date(2026, 2, 1))  # backwards
    assert start == reports.period_dates("this_quarter", None, None)[0]
    last_start, last_end = reports.period_dates("last_quarter", None, None)
    assert last_end + timedelta(days=1) == reports.period_dates("this_quarter", None, None)[0]
    assert last_start.day == 1 and last_start.month in (1, 4, 7, 10)
