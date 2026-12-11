"""Offers through the browser (Phase 17e): HR drafts an offer from the candidate's page,
another HR Manager approves it, the candidate opens their link, reads the letter and
accepts; the letter template is edited in settings."""

import html
import re
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import clock
from app.core.db import session_scope
from app.mail.models import MailOutbox
from app.modules.hr.models import Employee
from app.modules.recruitment.models import Application, Offer
from tests.conftest import csrf_token
from tests.web.test_careers_screens import _publish
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)
from tests.web.test_hr_screens import _add_and_invite
from tests.web.test_pipeline_screens import _apply
from tests.web.test_recruitment_screens import _make_hr_manager, _vacancy

pytestmark = pytest.mark.db


def _post(client: TestClient, url: str, data: dict[str, Any] | None = None) -> Any:
    return client.post(url, data={**(data or {}), "csrf_token": csrf_token(client)})


def _check_preview(admin: TestClient, app_id: str, values: dict[str, str]) -> None:  # noqa: F811
    r = _post(admin, f"/hr/recruitment/applicants/{app_id}/offers/preview", values)
    preview = html.unescape(r.text)
    assert "Dear Ngozi Eze" in preview and "₦300,000.00" in preview
    with session_scope() as db:
        assert db.scalars(select(Offer)).first() is None  # a preview saves nothing


def test_an_offer_from_draft_to_accepted(admin: TestClient) -> None:  # noqa: F811
    slug, question = _publish(admin)
    position = _vacancy()
    person, amaka = _add_and_invite(admin)
    visitor = TestClient(admin.app, base_url="http://localhost:8000")
    _apply(visitor, slug, question, "ngozi@example.com")
    with session_scope() as db:
        app_id = str(db.scalars(select(Application.id)).one())
    page = admin.get(f"/hr/recruitment/applicants/{app_id}").text
    assert f"/hr/recruitment/applicants/{app_id}/offers/new" in page
    form = html.unescape(admin.get(f"/hr/recruitment/applicants/{app_id}/offers/new").text)
    assert "Sales Executive" in form and 'value="250000.00"' in form

    values = {
        "position_id": position,
        "start_date": (clock.today() + timedelta(days=14)).isoformat(),
        "salary": "300,000",
        "probation_months": "3",
        "work_email": "ngozi.eze@example.ng",
        "expiry_days": "5",
        "terms": "",
        "action": "submit",
    }
    _check_preview(admin, app_id, values)
    r = _post(admin, f"/hr/recruitment/applicants/{app_id}/offers/new", {**values, "salary": ""})
    assert r.status_code == 422 and "monthly gross salary" in html.unescape(r.text)
    r = _post(admin, f"/hr/recruitment/applicants/{app_id}/offers/new", values)
    assert r.status_code == 200, r.text[:300]
    page = html.unescape(r.text)
    assert "Sent for approval." in page and "You can't approve an offer you drafted." in page
    assert "Dear Ngozi Eze" in page and "₦300,000.00" in page
    with session_scope() as db:
        offer_id = str(db.scalars(select(Offer.id)).one())
    preview = admin.get(f"/hr/recruitment/offers/{offer_id}/letter.pdf")
    assert preview.status_code == 200 and preview.content.startswith(b"%PDF")

    assert amaka.get(f"/hr/recruitment/offers/{offer_id}").status_code == 403
    _make_hr_manager(person)
    page = amaka.get(f"/hr/recruitment/offers/{offer_id}").text
    assert 'value="approve"' in page and 'value="return"' in page
    r = _post(amaka, f"/hr/recruitment/offers/{offer_id}/decide", {"decision": "approve"})
    assert r.status_code == 200 and "Approved and sent." in r.text
    with session_scope() as db:
        mail = db.scalars(
            select(MailOutbox).where(MailOutbox.template == "recruitment_offer")
        ).one()
    found = re.search(r"/careers/offer/([0-9a-f]+\.[0-9a-f]+)", mail.body_text)
    assert found
    token = found.group(1)

    page = html.unescape(visitor.get(f"/careers/offer/{token}").text)
    assert "Your offer" in page and "₦300,000.00 a month (gross)" in page
    letter = visitor.get(f"/careers/offer/{token}/letter.pdf")
    assert letter.status_code == 200 and letter.content.startswith(b"%PDF")
    tampered = token[:-1] + ("1" if token.endswith("0") else "0")
    assert visitor.get(f"/careers/offer/{tampered}").status_code == 404
    assert "Offer of employment" in page and "Dear Ngozi Eze" in page
    r = visitor.post(f"/careers/offer/{token}", data={"answer": "accept", "note": "Thank you!"})
    assert r.status_code == 200 and "You've accepted." in html.unescape(r.text)
    with session_scope() as db:
        employee = db.scalars(select(Employee).where(Employee.first_name == "Ngozi")).one()
        assert employee.work_email == "ngozi.eze@example.ng"
    page = html.unescape(admin.get(f"/hr/recruitment/offers/{offer_id}").text)
    assert "Accepted" in page and f"/hr/people/{employee.id}" in page


def test_the_offer_letter_template(admin: TestClient) -> None:  # noqa: F811
    page = admin.get("/hr/recruitment/settings").text
    assert "/hr/recruitment/settings/letters/offer" in page
    page = html.unescape(admin.get("/hr/recruitment/settings/letters/offer").text)
    assert "{expiry_date}" in page and "Dear Ngozi Okafor" in page
    r = _post(admin, "/hr/recruitment/settings/letters/offer", {"offer_letter": " "})
    assert r.status_code == 422 and "Write the letter." in r.text
    r = _post(
        admin, "/hr/recruitment/settings/letters/offer", {"offer_letter": "Hello {first_name}."}
    )
    assert r.status_code == 200 and "Settings saved." in r.text
    r = _post(
        admin,
        "/hr/recruitment/settings/offers",
        {"offer_expiry_days": "10", "probation_months": "3"},
    )
    assert r.status_code == 200
    page = admin.get("/hr/recruitment/settings").text
    assert (
        'name="probation_months" type="number" min="0" max="24" class="kx-input w-24" value="3"'
        in page
    )
