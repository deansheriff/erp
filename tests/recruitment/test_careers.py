"""The careers page (ADR 0040, 17b): which jobs show, applying with a CV and answers,
knock-outs, duplicates, the hidden trap field and the hourly limit."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.files.models import StoredFile
from app.modules.recruitment import careers, jobs, setup
from app.modules.recruitment.careers import ApplyInput, Upload
from app.modules.recruitment.jobs import QuestionInput
from app.modules.recruitment.models import Application, ApplicationAnswer, Job
from tests.recruitment.conftest import Rec

pytestmark = pytest.mark.db
PDF = b"%PDF-1.7\n% a CV\n"


def _published(rec: Rec, **overrides: object) -> Job:
    job_id = rec.job(**overrides)
    d = rec.actor("Dayo")
    jobs.save_question(
        rec.db, d, job_id, None, QuestionInput("Years of experience?", "number", knockout_below="2")
    )
    jobs.save_question(
        rec.db,
        d,
        job_id,
        None,
        QuestionInput("Do you live in Lagos?", "yes_no", knockout_answer="no"),
    )
    jobs.save_question(
        rec.db,
        d,
        job_id,
        None,
        QuestionInput("Expected salary?", "number", required=False, hr_only=True),
    )
    jobs.publish(rec.db, d, job_id)
    job = rec.db.get(Job, job_id)
    assert job is not None
    return job


def _answers(job: Job, rec: Rec, years: str = "4", lagos: str = "yes") -> dict[str, str]:
    qs = jobs.get(rec.db, rec.actor("Dayo"), job.id).questions
    return {str(qs[0].id): years, str(qs[1].id): lagos, str(qs[2].id): "300000"}


def _apply(
    rec: Rec, job: Job, address: str = "203.0.113.7", **overrides: object
) -> careers.Received | None:
    values: dict[str, object] = {
        "first_name": "Ngozi",
        "last_name": "Eze",
        "email": "Ngozi@Example.com",
        "phone": "0803 123 4567",
        "location": "Ikeja, Lagos",
        "cover_letter": "",
        "answers": _answers(job, rec),
        "consent": True,
        "talent_pool": True,
        "cv": Upload("ngozi-cv.pdf", "application/pdf", PDF),
        "cover_file": None,
    }
    values.update(overrides)
    return careers.apply(rec.db, job.slug, ApplyInput(**values), address=address)  # type: ignore[arg-type]


def test_only_published_public_jobs_show(rec: Rec) -> None:
    live = _published(rec)
    jobs.save(rec.db, rec.actor("Dayo"), None, rec.job_input(title="Draft only"))
    hidden = jobs.save(
        rec.db, rec.actor("Dayo"), None, rec.job_input(title="Internal", internal_only=True)
    )
    jobs.publish(rec.db, rec.actor("Dayo"), hidden)
    assert [item.job.id for item in careers.open_jobs(rec.db)] == [live.id]
    assert careers.open_jobs(rec.db)[0].is_new
    assert careers.filters(rec.db)["count"] == 1
    assert [i.job.id for i in careers.open_jobs(rec.db, search="ACCOUNTS")] == [live.id]
    assert careers.open_jobs(rec.db, location="remote") == []
    with pytest.raises(NotFound):
        careers.posting(rec.db, rec.db.get(Job, hidden).slug)  # type: ignore[union-attr]
    p = careers.posting(rec.db, live.slug)
    assert p.open and "<h2>About the role</h2>" in p.description_html and len(p.questions) == 3
    live.closing_date = clock.today() - timedelta(days=1)
    assert not careers.posting(rec.db, live.slug).open
    with pytest.raises(Conflict):
        _apply(rec, live)


def test_the_description_is_made_safe() -> None:
    html = careers.render_description("**Hi** <script>alert(1)</script> [x](javascript:alert(1))")
    assert "<strong>Hi</strong>" in html and "<script" not in html and "javascript:" not in html


def test_applying_saves_the_application_its_answers_and_cv(rec: Rec) -> None:
    job = _published(rec)
    received = _apply(rec, job)
    assert received is not None and received.number == "APP-00001"
    row = rec.db.scalars(select(Application)).one()
    assert row.email == "ngozi@example.com" and row.status == "active" and row.stage == "applied"
    assert row.talent_pool and row.consent_version == 1 and row.source == "careers"
    answers = rec.db.scalars(
        select(ApplicationAnswer).where(ApplicationAnswer.application_id == row.id)
    ).all()
    assert sorted(a.value for a in answers) == ["300000", "4", "yes"]
    assert [a.hr_only for a in answers if a.value == "300000"] == [True]
    cv = rec.db.get(StoredFile, row.cv_file_id)
    assert cv is not None and cv.purpose == "recruitment_cv"


def test_a_knockout_answer_rejects_straight_away(rec: Rec) -> None:
    job = _published(rec)
    _apply(rec, job, answers=_answers(job, rec, years="1"))
    row = rec.db.scalars(select(Application)).one()
    assert (row.status, row.rejection_reason) == ("rejected", "Screening answer")


def test_the_form_is_checked(rec: Rec) -> None:
    job = _published(rec)
    with pytest.raises(ValidationFailed) as exc:
        _apply(
            rec,
            job,
            first_name=" ",
            email="ngozi",
            phone="call me",
            consent=False,
            cv=None,
            answers={str(jobs.get(rec.db, rec.actor("Dayo"), job.id).questions[1].id): "maybe"},
        )
    errors = exc.value.field_errors or {}
    assert {"first_name", "email", "phone", "consent", "cv"} <= set(errors)
    qs = jobs.get(rec.db, rec.actor("Dayo"), job.id).questions
    assert errors[f"q_{qs[0].id}"] == "Answer this question."
    assert errors[f"q_{qs[1].id}"] == "Choose Yes or No."
    assert f"q_{qs[2].id}" not in errors  # optional
    setup.save_careers(
        rec.db, rec.actor("Chi"), intro="", privacy_notice="Notice.", rate_limit="5", cv_max_mb="1"
    )
    with pytest.raises(ValidationFailed) as exc:
        _apply(rec, job, cv=Upload("big.pdf", "application/pdf", PDF + b"0" * (1024 * 1024)))
    assert "too large" in (exc.value.field_errors or {})["cv"]


def test_applying_again_replaces_while_applied_then_is_refused(rec: Rec) -> None:
    job = _published(rec)
    _apply(rec, job)
    again = _apply(rec, job, phone="0809 999 0000", talent_pool=False)
    assert again is not None and again.number == "APP-00001"
    row = rec.db.scalars(select(Application)).one()
    assert row.phone == "0809 999 0000" and not row.talent_pool
    assert (
        len(
            rec.db.scalars(
                select(ApplicationAnswer).where(ApplicationAnswer.application_id == row.id)
            ).all()
        )
        == 3
    )
    row.stage = "screening"
    with pytest.raises(Conflict):
        _apply(rec, job)


def test_the_trap_field_and_the_hourly_limit(rec: Rec) -> None:
    job = _published(rec)
    assert _apply(rec, job, trap="http://spam.example") is None
    assert rec.db.scalars(select(Application)).first() is None
    for n in range(4):  # the trap counted as one of the five
        _apply(rec, job, email=f"person{n}@example.com")
    with pytest.raises(Conflict, match="Too many applications"):
        _apply(rec, job, email="sixth@example.com")
    assert _apply(rec, job, address="198.51.100.2", email="other@example.com") is not None
    assert careers.prune_attempts(rec.db) == 0  # nothing older than a day
    assert careers.address_hash("203.0.113.7") != "203.0.113.7"


def test_the_careers_account_attaches_files_and_nothing_else(rec: Rec) -> None:
    job = _published(rec)
    _apply(rec, job)
    from app.authz import engine
    from app.identity.models import User

    account = rec.db.scalars(select(User).where(User.email == "careers@service.invalid")).one()
    assert account.password_hash is None
    assert engine.check(rec.db, account.id, "recruitment.application.submit")
    assert not engine.check(rec.db, account.id, "recruitment.job.manage")
    assert uuid.UUID(str(account.id))
