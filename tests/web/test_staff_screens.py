"""Employees applying, erasing and the report through the browser and the app (Phase 17f):
an employee sees an internal job under HR → Jobs, applies and withdraws; the app lists
and applies; HR erases a candidate and reads the report."""

import html
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import session_scope
from app.modules.recruitment.models import Application, ApplicationCount, Job
from tests.conftest import csrf_token
from tests.notifications.test_app_api import _employee_phone
from tests.web.test_careers_screens import _publish
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)
from tests.web.test_hr_screens import _add_and_invite

pytestmark = pytest.mark.db


def _post(client: TestClient, url: str, data: dict[str, Any] | None = None) -> Any:
    return client.post(url, data={**(data or {}), "csrf_token": csrf_token(client)})


def _send(client: TestClient, url: str, data: dict[str, str]) -> Any:
    """The application form is multipart, as it can carry a CV."""
    return client.post(
        url,
        data=data,
        files={"cv": ("", b"", "application/octet-stream")},
        headers={"X-CSRF-Token": csrf_token(client)},
    )


def _make_internal(slug: str) -> str:
    with session_scope() as db:
        job = db.scalars(select(Job).where(Job.slug == slug)).one()
        job.internal_only = True
        return str(job.id)


def test_an_employee_applies_and_withdraws(admin: TestClient) -> None:  # noqa: F811
    slug, question = _publish(admin)
    job_id = _make_internal(slug)
    _, amaka = _add_and_invite(admin)
    assert 'href="/me/jobs"' in amaka.get("/directory").text
    page = html.unescape(amaka.get("/me/jobs").text)
    assert "Sales Executive" in page and "Internal" in page
    form = html.unescape(amaka.get(f"/me/jobs/{job_id}").text)
    assert "From your HR record" in form and "Your manager isn't told." in form
    r = _send(amaka, f"/me/jobs/{job_id}", {})
    assert r.status_code == 422 and "Answer this question." in r.text
    r = _send(amaka, f"/me/jobs/{job_id}", {f"q_{question}": "yes", "note": "Keen to move."})
    assert r.status_code == 200 and "Application sent." in r.text
    with session_scope() as db:
        row = db.scalars(select(Application)).one()
        assert row.source == "internal" and row.first_name == "Amaka"
        app_id = str(row.id)
    page = html.unescape(amaka.get("/me/jobs").text)
    assert "Your applications" in page and "Applied" in page
    candidate = admin.get(f"/hr/recruitment/applicants/{app_id}").text
    assert "Internal" in candidate and "Applied from their profile" in candidate
    r = _post(amaka, f"/me/jobs/applications/{app_id}/withdraw")
    assert r.status_code == 200 and "Application withdrawn." in r.text


def test_hr_erases_a_candidate_and_reads_the_report(admin: TestClient) -> None:  # noqa: F811
    slug, question = _publish(admin)
    _make_internal(slug)
    _, amaka = _add_and_invite(admin)
    with session_scope() as db:
        job_id = str(db.scalars(select(Job.id)).one())
    _send(amaka, f"/me/jobs/{job_id}", {f"q_{question}": "yes"})
    with session_scope() as db:
        app_id = str(db.scalars(select(Application.id)).one())
    page = html.unescape(admin.get(f"/hr/recruitment/applicants/{app_id}").text)
    assert "Erase this candidate" in page
    r = _post(admin, f"/hr/recruitment/applicants/{app_id}/erase", {"confirm": "nope"})
    assert r.status_code == 422 and "Type erase to confirm." in r.text
    r = _post(admin, f"/hr/recruitment/applicants/{app_id}/erase", {"confirm": "erase"})
    assert r.status_code == 200 and "Candidate erased." in r.text
    with session_scope() as db:
        assert db.scalars(select(Application)).first() is None
        assert db.scalars(select(ApplicationCount.source)).one() == "internal"

    page = html.unescape(admin.get("/hr/recruitment/reports").text)
    assert "Recruitment report" in page and "Includes 1 application since deleted" in page
    assert 'href="/hr/recruitment/reports"' in page
    csv = admin.get("/hr/recruitment/reports?format=csv")
    assert csv.headers["content-type"].startswith("text/csv")
    assert "Total,,1,1,0,0,0," in csv.text
    assert (
        admin.get(
            "/hr/recruitment/reports?period=custom&start=2026-01-01&end=2026-01-31"
        ).status_code
        == 200
    )
    assert amaka.get("/hr/recruitment/reports").status_code == 403


def test_the_app_lists_jobs_and_applies(client: TestClient, installed: Any) -> None:
    phone = _employee_phone(client, installed)
    slug, question = _publish(client)
    job_id = _make_internal(slug)
    listing = client.get("/api/v1/recruitment/jobs", headers=phone)
    assert listing.status_code == 200, listing.text
    [job] = listing.json()["jobs"]
    assert job["id"] == job_id and job["internal_only"] and not job["applied"]
    detail = client.get(f"/api/v1/recruitment/jobs/{job_id}", headers=phone).json()
    assert detail["can_apply"] and detail["questions"][0]["kind"] == "yes_no"
    bad = client.post(
        f"/api/v1/recruitment/jobs/{job_id}/apply", json={"answers": {}}, headers=phone
    )
    assert bad.status_code == 422
    ok = client.post(
        f"/api/v1/recruitment/jobs/{job_id}/apply",
        json={"answers": {question: "yes"}, "note": "From my phone."},
        headers=phone,
    )
    assert ok.status_code == 200, ok.text
    mine = client.get("/api/v1/recruitment/jobs", headers=phone).json()["applications"]
    assert [(m["status"], m["can_withdraw"]) for m in mine] == [("applied", True)]
    r = client.post(f"/api/v1/recruitment/applications/{mine[0]['id']}/withdraw", headers=phone)
    assert r.status_code == 200
    again = client.get("/api/v1/recruitment/jobs", headers=phone).json()["applications"]
    assert again[0]["status"] == "withdrawn"
