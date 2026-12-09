"""Jobs (ADR 0040, 17a): written from an approved requisition or standalone, published
and closed (by hand or after the closing date), with screening questions and knock-outs."""

from datetime import timedelta

import pytest

from app.core import clock
from app.core.errors import Conflict, PermissionDenied, ValidationFailed
from app.modules.recruitment import jobs, requisitions
from app.modules.recruitment.jobs import QuestionInput
from app.modules.recruitment.models import Job, JobQuestion
from tests.recruitment.conftest import Rec

pytestmark = pytest.mark.db


def test_a_job_is_written_from_an_approved_requisition(rec: Rec) -> None:
    rid = rec.raise_for(
        "Chi", rec.hr_assistant, openings="2", budget_min="250000", budget_max="350000"
    )
    with pytest.raises(Conflict):  # not approved yet
        jobs.defaults(rec.db, rec.actor("Dayo"), rid)
    requisitions.decide(rec.db, rec.actor("Ada"), rid, approve=True, note="")
    start = jobs.defaults(rec.db, rec.actor("Dayo"), rid)
    assert start["title"] == "HR Assistant" and start["openings"] == "2"
    assert start["salary_min"] == "250000.00" and start["criteria"].splitlines()[0] == "Skills"
    job_id = jobs.save(
        rec.db, rec.actor("Dayo"), None, rec.job_input(title="HR Assistant"), requisition_id=rid
    )
    job = rec.db.get(Job, job_id)
    assert job is not None and job.status == "draft" and job.slug == "hr-assistant-ikeja"
    assert job.position_id == rec.hr_assistant and not job.talent_pool
    assert job.hiring_manager_id == rec.employee("Chi")
    with pytest.raises(Conflict):  # one job per requisition
        jobs.save(rec.db, rec.actor("Dayo"), None, rec.job_input(), requisition_id=rid)
    view = requisitions.get(rec.db, rec.actor("Chi"), rid)
    assert view.job_id == job_id and [s.state for s in view.steps][:4] == [
        "done",
        "done",
        "done",
        "current",
    ]


def test_a_standalone_job_is_a_talent_pool_with_its_own_slug(rec: Rec) -> None:
    first = jobs.save(rec.db, rec.actor("Dayo"), None, rec.job_input(title="General applications"))
    second = jobs.save(rec.db, rec.actor("Dayo"), None, rec.job_input(title="General applications"))
    a, b = rec.db.get(Job, first), rec.db.get(Job, second)
    assert a is not None and b is not None and a.talent_pool and a.requisition_id is None
    assert (a.slug, b.slug) == ("general-applications-ikeja", "general-applications-ikeja-2")
    with pytest.raises(PermissionDenied):
        jobs.save(rec.db, rec.actor("Bola"), None, rec.job_input())


def test_the_listing_is_checked(rec: Rec) -> None:
    with pytest.raises(ValidationFailed) as exc:
        jobs.save(
            rec.db,
            rec.actor("Dayo"),
            None,
            rec.job_input(
                title="",
                location="remote",
                employment_type="Gig",
                salary_min="300000",
                salary_max="200000",
                show_salary=True,
                openings="0",
            ),
        )
    errors = exc.value.field_errors or {}
    assert set(errors) >= {"title", "location", "employment_type", "salary_max", "openings"}
    remote = jobs.save(
        rec.db, rec.actor("Dayo"), None, rec.job_input(location="remote", work_pattern="remote")
    )
    assert rec.db.get(Job, remote).branch_id is None  # type: ignore[union-attr]


def test_publishing_and_closing(rec: Rec) -> None:
    job_id = rec.job(description="")
    with pytest.raises(ValidationFailed) as exc:
        jobs.publish(rec.db, rec.actor("Dayo"), job_id)
    assert "description" in (exc.value.field_errors or {})
    jobs.save(rec.db, rec.actor("Dayo"), job_id, rec.job_input(closing_date=clock.today()))
    jobs.publish(rec.db, rec.actor("Dayo"), job_id)
    job = rec.db.get(Job, job_id)
    assert job is not None and job.status == "published" and job.published_at is not None
    with pytest.raises(Conflict):
        jobs.publish(rec.db, rec.actor("Dayo"), job_id)
    assert jobs.close_expired(rec.db) == 0  # closes after the closing date, not on it
    job.closing_date = clock.today() - timedelta(days=1)
    assert jobs.close_expired(rec.db) == 1 and job.status == "closed"
    with pytest.raises(ValidationFailed):  # republishing with a passed closing date
        jobs.publish(rec.db, rec.actor("Dayo"), job_id)
    with pytest.raises(Conflict):
        jobs.close(rec.db, rec.actor("Dayo"), job_id)
    counts = jobs.tab_counts(rec.db, rec.actor("Dayo"))
    assert counts["closed"] == 1 and counts["all"] == 1


def test_screening_questions_and_knockouts(rec: Rec) -> None:
    job_id = rec.job()
    d = rec.actor("Dayo")
    years = jobs.save_question(
        rec.db, d, job_id, None, QuestionInput("Years of experience?", "number", knockout_below="2")
    )
    lagos = jobs.save_question(
        rec.db,
        d,
        job_id,
        None,
        QuestionInput("Do you live in Lagos?", "yes_no", knockout_answer="no"),
    )
    notice = jobs.save_question(
        rec.db,
        d,
        job_id,
        None,
        QuestionInput(
            "Notice period?",
            "choice",
            choices="None\n1 month\n3 months",
            knockout_choices="3 months",
        ),
    )
    jobs.save_question(
        rec.db, d, job_id, None, QuestionInput("Expected salary (₦)?", "number", hr_only=True)
    )
    rows = {q.id: q for q in rec.db.query(JobQuestion).filter(JobQuestion.job_id == job_id)}
    assert rows[years].knockout == {"below": "2"} and rows[lagos].knockout == {"answer": "no"}
    assert rows[notice].knockout == {"answers": ["3 months"]}

    for bad, key in (
        (QuestionInput("", "text"), "q_text"),
        (QuestionInput("Pick", "choice", choices="Only one"), "q_choices"),
        (
            QuestionInput("Pick", "choice", choices="A\nB", knockout_choices="C"),
            "q_knockout_choices",
        ),
        (
            QuestionInput("Pick", "choice", choices="A\nB", knockout_choices="A\nB"),
            "q_knockout_choices",
        ),
        (QuestionInput("Salary", "number", hr_only=True, knockout_below="1"), "q_hr_only"),
        (QuestionInput("Years", "number", knockout_below="lots"), "q_knockout_below"),
    ):
        with pytest.raises(ValidationFailed) as exc:
            jobs.save_question(rec.db, d, job_id, None, bad)
        assert key in (exc.value.field_errors or {}), key

    jobs.move_question(rec.db, d, job_id, lagos, up=True)
    order = [q.id for q in jobs.get(rec.db, d, job_id).questions]
    assert order[:2] == [lagos, years]
    jobs.delete_question(rec.db, d, job_id, years)
    assert [q.position for q in jobs.get(rec.db, d, job_id).questions] == [0, 1, 2]
    jobs.save_question(
        rec.db, d, job_id, lagos, QuestionInput("Do you live in Lagos State?", "yes_no")
    )
    assert rec.db.get(JobQuestion, lagos).knockout is None  # type: ignore[union-attr]

    jobs.publish(rec.db, d, job_id)
    jobs.close(rec.db, d, job_id)
    with pytest.raises(Conflict):
        jobs.save_question(rec.db, d, job_id, None, QuestionInput("Late?", "text"))


def test_jobs_list_and_filters(rec: Rec) -> None:
    published = rec.job()
    jobs.publish(rec.db, rec.actor("Dayo"), published)
    jobs.save(
        rec.db, rec.actor("Dayo"), None, rec.job_input(title="Driver", employment_type="Contract")
    )
    d = rec.actor("Dayo")
    assert [r.job.id for r in jobs.list_jobs(rec.db, d, tab="published")] == [published]
    assert [
        r.job.title for r in jobs.list_jobs(rec.db, d, tab="all", employment_type="Contract")
    ] == ["Driver"]
    assert [r.job.title for r in jobs.list_jobs(rec.db, d, tab="all", search="acc")] == [
        "Accounts Officer"
    ]
    assert jobs.list_jobs(rec.db, d, tab="all")[0].location.startswith("Ikeja")
    assert [r.number for r in requisitions.approved_without_job(rec.db)] == []
