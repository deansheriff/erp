"""The careers page through a job seeker's eyes (Phase 17b): HR publishes a job; a visitor
who isn't signed in sees it, applies with a CV and an answer, and sees the confirmation;
a form with problems comes back with them marked; and a signed-in visitor can apply too
(the boosted form carries the CSRF header)."""

import html
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import session_scope
from app.modules.recruitment.models import Application, Job, JobQuestion
from tests.conftest import csrf_token
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.db
PDF = b"%PDF-1.7\n% Ngozi's CV\n"


def _post(client: TestClient, url: str, data: dict[str, Any]) -> Any:
    return client.post(url, data={**data, "csrf_token": csrf_token(client)})


def _publish(admin: TestClient) -> tuple[str, str]:  # noqa: F811
    r = _post(
        admin,
        "/hr/recruitment/jobs/new",
        {
            "title": "Sales Executive",
            "location": "remote",
            "work_pattern": "remote",
            "employment_type": "Full-time",
            "openings": "1",
            "description": "## About the role\n- Win new accounts\n- Keep them happy",
            "criteria": "Skills",
            "salary_min": "250000",
            "salary_max": "350000",
            "show_salary": "on",
        },
    )
    assert r.status_code == 200, r.text[:300]
    with session_scope() as db:
        job = db.scalars(select(Job)).one()
        job_id, slug = str(job.id), job.slug
    _post(
        admin,
        f"/hr/recruitment/jobs/{job_id}/questions",
        {
            "q_text": "Do you live in Lagos?",
            "q_kind": "yes_no",
            "q_knockout_answer": "no",
            "q_required": "on",
        },
    )
    r = _post(
        admin,
        f"/hr/recruitment/jobs/{job_id}",
        {
            "title": "Sales Executive",
            "location": "remote",
            "work_pattern": "remote",
            "employment_type": "Full-time",
            "openings": "1",
            "description": "## About the role\n- Win new accounts\n- Keep them happy",
            "criteria": "Skills",
            "salary_min": "250000",
            "salary_max": "350000",
            "show_salary": "on",
            "then": "publish",
        },
    )
    assert "Published." in r.text
    with session_scope() as db:
        question = str(db.scalars(select(JobQuestion.id)).one())
    return slug, question


def test_a_visitor_finds_a_job_and_applies(admin: TestClient) -> None:  # noqa: F811
    slug, question = _publish(admin)
    visitor = TestClient(admin.app, base_url="http://localhost:8000")
    page = html.unescape(visitor.get("/careers").text)
    assert "Work with us" in page and "Sales Executive" in page and "1 open job" in page
    assert "₦250,000.00 – ₦350,000.00 a month" in page  # noqa: RUF001
    job = visitor.get(f"/careers/{slug}")
    assert job.status_code == 200 and "<h2>About the role</h2>" in job.text
    assert "Do you live in Lagos?" in job.text and 'name="website"' in job.text
    assert visitor.get("/careers/privacy").status_code == 200
    assert visitor.get("/careers/no-such-job").status_code == 404

    fields = {
        "first_name": "Ngozi",
        "last_name": "Eze",
        "email": "ngozi@example.com",
        "phone": "0803 123 4567",
        "location": "Ikeja",
        f"q_{question}": "yes",
    }
    r = visitor.post(
        f"/careers/{slug}",
        data=fields,
        files={"cv": ("cv.pdf", PDF, "application/pdf")},
        headers={"Origin": "http://localhost:8000"},
    )
    assert r.status_code == 422 and "Agree to the privacy notice to apply." in r.text
    assert 'value="Ngozi"' in r.text  # what they typed is kept
    r = visitor.post(
        f"/careers/{slug}",
        data={**fields, "consent": "on"},
        files={"cv": ("cv.pdf", PDF, "application/pdf")},
        headers={"Origin": "http://localhost:8000"},
    )
    assert r.status_code == 200, r.text[:300]
    page = html.unescape(r.text)
    assert "Application sent" in page and "Thanks, Ngozi." in page and "APP-00001" in page
    with session_scope() as db:
        row = db.scalars(select(Application)).one()
        assert row.cv_file_id is not None and row.status == "active"

    r = visitor.post(
        f"/careers/{slug}",
        data={**fields, "consent": "on"},
        headers={"Origin": "https://evil.example"},
    )
    assert r.status_code == 403  # another site can't post the form


def test_a_signed_in_visitor_can_apply_too(admin: TestClient) -> None:  # noqa: F811
    slug, question = _publish(admin)
    r = admin.post(
        f"/careers/{slug}",
        data={
            "first_name": "Fatima",
            "last_name": "Bello",
            "email": "fatima@example.com",
            "phone": "0803 000 0000",
            f"q_{question}": "no",
            "consent": "on",
        },
        files={"cv": ("cv.pdf", PDF, "application/pdf")},
        headers={"X-CSRF-Token": csrf_token(admin)},
    )
    assert r.status_code == 200 and "Application sent" in r.text
    with session_scope() as db:
        row = db.scalars(select(Application)).one()
        assert (row.status, row.rejection_reason) == ("rejected", "Screening answer")
