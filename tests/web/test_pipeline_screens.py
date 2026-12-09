"""The pipeline through HR's eyes (Phase 17c): a visitor applies and keeps the withdraw
link; HR sees the applicants as a list and a board, opens the candidate, adds a note,
moves them on, rejects them, holds and edits the email; the wording is changed in the
settings; and the candidate withdraws another application with their link."""

import html
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import session_scope
from app.modules.recruitment.models import Application, RejectionEmail
from tests.conftest import csrf_token
from tests.web.test_careers_screens import PDF, _publish
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.db


def _post(client: TestClient, url: str, data: dict[str, Any] | None = None) -> Any:
    return client.post(url, data={**(data or {}), "csrf_token": csrf_token(client)})


def _apply(visitor: TestClient, slug: str, question: str, email: str) -> Any:
    return visitor.post(
        f"/careers/{slug}",
        data={
            "first_name": "Ngozi",
            "last_name": "Eze",
            "email": email,
            "phone": "0803 123 4567",
            f"q_{question}": "yes",
            "consent": "on",
        },
        files={"cv": ("cv.pdf", PDF, "application/pdf")},
        headers={"Origin": "http://localhost:8000"},
    )


def test_from_applying_to_rejecting(admin: TestClient) -> None:  # noqa: F811
    slug, question = _publish(admin)
    visitor = TestClient(admin.app, base_url="http://localhost:8000")
    r = _apply(visitor, slug, question, "ngozi@example.com")
    assert "Withdraw your application" in r.text
    with session_scope() as db:
        app = db.scalars(select(Application)).one()
        app_id, job_id = str(app.id), str(app.job_id)

    for page in (
        f"/hr/recruitment/jobs/{job_id}/applicants",
        f"/hr/recruitment/jobs/{job_id}/applicants?view=board",
        f"/hr/recruitment/jobs/{job_id}/applicants?tab=rejected&q=ngozi&pool=1",
        "/hr/recruitment/settings/emails/rejection",
    ):
        assert admin.get(page).status_code == 200, page
    assert "Ngozi Eze" in admin.get(f"/hr/recruitment/jobs/{job_id}/applicants").text
    page = html.unescape(admin.get(f"/hr/recruitment/applicants/{app_id}").text)
    assert "Do you live in Lagos?" in page and "Move to Screening" in page and "cv.pdf" in page

    r = _post(admin, f"/hr/recruitment/applicants/{app_id}/notes", {"note": "Strong on the phone."})
    assert "Note added." in r.text and "Strong on the phone." in r.text
    r = _post(admin, f"/hr/recruitment/applicants/{app_id}/move", {"to": "screening"})
    assert "Moved." in r.text
    r = _post(admin, f"/hr/recruitment/applicants/{app_id}/move", {"to": "rejected"})
    assert r.status_code == 422 and "Choose a reason." in r.text
    r = _post(
        admin, f"/hr/recruitment/applicants/{app_id}/move", {"to": "rejected", "reason": "Other"}
    )
    page = html.unescape(r.text)
    assert "Rejected." in page and "Rejection email" in page and "Hold it" in page
    r = _post(admin, f"/hr/recruitment/applicants/{app_id}/rejection-email/hold", {"held": "1"})
    assert "Rejection email held." in r.text and "Let it go" in r.text
    assert "Subject" in admin.get(f"/hr/recruitment/applicants/{app_id}?edit=email").text
    r = _post(
        admin,
        f"/hr/recruitment/applicants/{app_id}/rejection-email",
        {"subject": "About Sales Executive", "body": "Dear Ngozi, thank you."},
    )
    assert "Rejection email changed." in r.text
    with session_scope() as db:
        email = db.scalars(select(RejectionEmail)).one()
        assert (email.status, email.subject) == ("held", "About Sales Executive")

    r = _post(
        admin,
        "/hr/recruitment/settings/emails/rejection",
        {
            "rejection_subject": "Thanks for applying to {job}",
            "rejection_body": "Dear {first_name}",
        },
    )
    assert r.status_code == 200 and "Settings saved." in r.text
    r = _post(admin, "/hr/recruitment/settings/emails/rejection", {"rejection_subject": ""})
    assert r.status_code == 422


def test_bulk_moves_and_the_withdraw_link(admin: TestClient) -> None:  # noqa: F811
    slug, question = _publish(admin)
    visitor = TestClient(admin.app, base_url="http://localhost:8000")
    first = _apply(visitor, slug, question, "a@example.com")
    _apply(visitor, slug, question, "b@example.com")
    with session_scope() as db:
        rows = db.scalars(select(Application).order_by(Application.number)).all()
        ids, job_id = [str(a.id) for a in rows], str(rows[0].job_id)
    r = _post(
        admin,
        f"/hr/recruitment/jobs/{job_id}/applicants/move",
        {f"app_{ids[0]}": "on", f"app_{ids[1]}": "on", "to": "interview"},
    )
    assert "Applicants moved." in r.text
    r = _post(
        admin,
        f"/hr/recruitment/jobs/{job_id}/applicants/move",
        {f"app_{ids[0]}": "on", "to": "rejected"},
    )
    assert "Choose a reason before rejecting." in r.text
    with session_scope() as db:
        assert {a.stage for a in db.scalars(select(Application))} == {"interview"}

    link = re.search(r'href="(/careers/withdraw/[^"]+)"', first.text)
    assert link
    page = visitor.get(link.group(1))
    assert page.status_code == 200 and "Withdraw your application?" in page.text
    r = visitor.post(
        link.group(1),
        data={"note": "Took another job"},
        headers={"Origin": "http://localhost:8000"},
    )
    assert r.status_code == 200 and "Application withdrawn" in r.text
    assert visitor.get("/careers/withdraw/not-a-real-token").status_code == 404
    with session_scope() as db:
        statuses = [a.status for a in db.scalars(select(Application).order_by(Application.number))]
        assert statuses == ["withdrawn", "active"]
