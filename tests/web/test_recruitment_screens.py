"""Recruitment through the browser's eyes (Phase 17a): every page renders; the
administrator raises a requisition for a vacant Sales Executive post with Amaka as hiring
manager; Amaka, an HR Manager, approves it; the administrator writes the job, adds a
screening question and publishes it; and a stage is added in the settings."""

import html
import uuid
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.authz import engine
from app.authz.models import Role, RoleAssignment
from app.core import clock
from app.core.db import session_scope
from app.modules.hr.models import Employee
from app.modules.recruitment.models import Job, JobRequisition
from app.org import resolver
from app.org.models import Department, Position
from tests.conftest import csrf_token
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)
from tests.web.test_hr_screens import _add_and_invite

pytestmark = pytest.mark.db


def _post(client: TestClient, url: str, data: dict[str, Any] | None = None) -> Any:
    return client.post(url, data={**(data or {}), "csrf_token": csrf_token(client)})


def _vacancy() -> str:
    with session_scope() as db:
        sales = Department(code="SAL", name="Sales")
        db.add(sales)
        db.flush()
        position = Position(title="Sales Executive", department_id=sales.id)
        db.add(position)
        db.flush()
        resolver.bump_version(db)
        return str(position.id)


def _make_hr_manager(employee_id: uuid.UUID) -> None:
    with session_scope() as db:
        user_id = db.scalars(select(Employee.user_id).where(Employee.id == employee_id)).one()
        role = db.scalars(select(Role).where(Role.template_key == "hr_manager")).one()
        db.add(
            RoleAssignment(
                user_id=user_id,
                role_id=role.id,
                valid_from=clock.now() - timedelta(minutes=1),
                reason="test",
            )
        )
        engine.bump_version(db)


def test_every_recruitment_page_renders(admin: TestClient) -> None:  # noqa: F811
    r = admin.get("/hr/recruitment", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/hr/recruitment/jobs"
    for page in (
        "/hr/recruitment/requisitions",
        "/hr/recruitment/requisitions?tab=all",
        "/hr/recruitment/requisitions/new",
        "/hr/recruitment/jobs",
        "/hr/recruitment/jobs?tab=draft&location=remote",
        "/hr/recruitment/jobs/new",
        "/hr/recruitment/settings",
    ):
        assert admin.get(page).status_code == 200, page
    assert 'href="/hr/recruitment"' in admin.get("/hr/recruitment/jobs").text
    r = _post(admin, "/hr/recruitment/requisitions/new", {"kind": "existing", "then": "send"})
    assert r.status_code == 422 and "Choose a vacant position." in html.unescape(r.text)
    r = _post(admin, "/hr/recruitment/settings/offers", {"offer_expiry_days": "0"})
    assert r.status_code == 422 and "whole number from 1 to 90" in r.text


def test_a_requisition_from_raising_to_a_published_job(admin: TestClient) -> None:  # noqa: F811
    position = _vacancy()
    person, amaka = _add_and_invite(admin)
    assert amaka.get("/hr/recruitment/jobs").status_code != 200  # not hers, yet

    r = _post(
        admin,
        "/hr/recruitment/requisitions/new",
        {
            "kind": "existing",
            "position_id": position,
            "openings": "2",
            "hiring_manager_id": str(person),
            "reason": "Lekki enquiries are up a third.",
            "budget_min": "250000",
            "budget_max": "350000",
            "then": "send",
        },
    )
    assert r.status_code == 200, r.text[:400]
    page = html.unescape(r.text)
    assert "REQ-00001 · Sales Executive" in page and "Waiting for approval" in page
    assert "another HR Manager must approve it" in page and "₦250,000.00" in page
    with session_scope() as db:
        rid = str(db.scalars(select(JobRequisition.id)).one())

    _make_hr_manager(person)
    page = amaka.get(f"/hr/recruitment/requisitions/{rid}").text
    assert 'value="approve"' in page
    r = _post(amaka, f"/hr/recruitment/requisitions/{rid}/decide", {"decision": "reject"})
    assert r.status_code == 422 and "Say why it" in html.unescape(r.text)
    r = _post(amaka, f"/hr/recruitment/requisitions/{rid}/decide", {"decision": "approve"})
    assert r.status_code == 200 and "Approved. HR can now write the job." in r.text

    jobs_page = admin.get("/hr/recruitment/jobs").text
    assert f"/hr/recruitment/jobs/new?requisition={rid}" in jobs_page
    form = html.unescape(admin.get(f"/hr/recruitment/jobs/new?requisition={rid}").text)
    assert 'value="Sales Executive"' in form and 'value="250000.00"' in form
    r = _post(
        admin,
        "/hr/recruitment/jobs/new",
        {
            "requisition_id": rid,
            "title": "Sales Executive",
            "location": "remote",
            "work_pattern": "remote",
            "employment_type": "Full-time",
            "openings": "2",
            "description": "## About the role\nWin new accounts across Lagos.",
            "criteria": "Skills\nCommunication",
        },
    )
    assert r.status_code == 200, r.text[:400]
    with session_scope() as db:
        job_id = str(db.scalars(select(Job.id)).one())
    r = _post(
        admin,
        f"/hr/recruitment/jobs/{job_id}/questions",
        {
            "q_text": "Years of sales experience?",
            "q_kind": "number",
            "q_knockout_below": "2",
            "q_required": "on",
        },
    )
    assert r.status_code == 200 and "Below 2 rejects" in html.unescape(r.text)
    r = _post(
        admin,
        f"/hr/recruitment/jobs/{job_id}",
        {
            "title": "Sales Executive",
            "location": "remote",
            "work_pattern": "remote",
            "employment_type": "Full-time",
            "openings": "2",
            "description": "## About the role\nWin new accounts across Lagos.",
            "criteria": "Skills",
            "then": "publish",
        },
    )
    assert r.status_code == 200 and "Published." in r.text
    with session_scope() as db:
        job = db.get(Job, uuid.UUID(job_id))
        assert (
            job is not None and job.status == "published" and job.slug == "sales-executive-remote"
        )
    assert "Job published" in admin.get("/hr/recruitment/requisitions?tab=all").text


def test_settings_lists_are_edited_in_place(admin: TestClient) -> None:  # noqa: F811
    r = _post(
        admin,
        "/hr/recruitment/settings/stages",
        {
            "count": "2",
            "key_0": "screening",
            "item_0": "Phone screen",
            "key_1": "interview",
            "item_1": "Interview",
            "item_new": "Assessment",
        },
    )
    assert r.status_code == 200 and "Settings saved." in r.text
    assert 'value="Phone screen"' in r.text and 'value="Assessment"' in r.text
    r = _post(
        admin,
        "/hr/recruitment/settings/employment_types",
        {"count": "2", "item_0": "Full-time", "item_1": "Contract", "remove": "1"},
    )
    assert 'value="Contract"' not in r.text
