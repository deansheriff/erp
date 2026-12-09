"""Interviews through the browser (Phase 17d): HR books an interview from the candidate's
page, the interview page shows it, the candidate opens their link, adds it to their
calendar and says they can't make it, HR fills in a scorecard (on the panel), and the
profile page loads the "Your interviews" card."""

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
from app.modules.recruitment.models import Application, Interview
from tests.conftest import csrf_token
from tests.web.test_careers_screens import _publish
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)
from tests.web.test_hr_screens import _add_and_invite
from tests.web.test_pipeline_screens import _apply

pytestmark = pytest.mark.db


def _post(client: TestClient, url: str, data: dict[str, Any] | None = None) -> Any:
    return client.post(url, data={**(data or {}), "csrf_token": csrf_token(client)})


def test_booking_scoring_and_the_candidates_link(admin: TestClient) -> None:  # noqa: F811
    slug, question = _publish(admin)
    person, amaka = _add_and_invite(admin)
    visitor = TestClient(admin.app, base_url="http://localhost:8000")
    _apply(visitor, slug, question, "ngozi@example.com")
    with session_scope() as db:
        app_id = str(db.scalars(select(Application.id)).one())
    page = admin.get(f"/hr/recruitment/applicants/{app_id}").text
    assert f"/hr/recruitment/applicants/{app_id}/interviews/new" in page
    assert admin.get(f"/hr/recruitment/applicants/{app_id}/interviews/new").status_code == 200

    day = (clock.today() + timedelta(days=2)).isoformat()
    form = {
        "day": day,
        "time": "10:30",
        "minutes": "45",
        "mode": "video",
        "video_link": "https://meet.example.com/xyz",
        "message": "Bring your ID.",
    }
    r = _post(admin, f"/hr/recruitment/applicants/{app_id}/interviews/new", form)
    assert r.status_code == 422 and "Choose who" in html.unescape(r.text)
    r = _post(
        admin,
        f"/hr/recruitment/applicants/{app_id}/interviews/new",
        {**form, f"panel_{person}": "on"},
    )
    assert r.status_code == 200 and "Interview booked." in r.text
    with session_scope() as db:
        interview_id = str(db.scalars(select(Interview.id)).one())
        mail = db.scalars(
            select(MailOutbox).where(MailOutbox.to_address == "ngozi@example.com")
        ).one()
    token = re.search(r"/careers/interview/([0-9a-f]+\.[0-9a-f]+)", mail.body_text)
    assert token

    # Amaka is on the panel: she sees the interview and scores it.
    page = html.unescape(amaka.get(f"/hr/recruitment/interviews/{interview_id}").text)
    assert "Your scorecard" in page and "You'll see the others' scores" in page
    r = _post(
        amaka,
        f"/hr/recruitment/interviews/{interview_id}/scorecard",
        {"score_0": "4", "recommendation": "yes", "notes": "Good."},
    )
    assert r.status_code == 200 and "Scorecard saved." in r.text and "Averages" in r.text
    card = amaka.get("/hr/recruitment/interviews/mine").text
    assert "Ngozi Eze" in card and "CV and scorecard" in card
    assert 'hx-get="/hr/recruitment/interviews/mine"' in amaka.get("/me").text

    page = visitor.get(f"/careers/interview/{token.group(1)}")
    assert (
        page.status_code == 200 and "Join the call" in page.text and "Bring your ID." in page.text
    )
    ics = visitor.get(f"/careers/interview/{token.group(1)}/calendar.ics")
    assert (
        ics.headers["content-type"].startswith("text/calendar") and b"BEGIN:VEVENT" in ics.content
    )
    r = visitor.post(
        f"/careers/interview/{token.group(1)}",
        data={"note": "Clash with an exam"},
        headers={"Origin": "http://localhost:8000"},
    )
    assert "Thanks for letting us know" in r.text
    assert "can't make it" in html.unescape(
        admin.get(f"/hr/recruitment/interviews/{interview_id}").text
    )
    assert visitor.get("/careers/interview/bad.token").status_code == 404

    r = _post(admin, f"/hr/recruitment/interviews/{interview_id}/cancel")
    assert "Interview cancelled." in r.text
    with session_scope() as db:
        assert db.scalars(select(Interview.status)).one() == "cancelled"
        assert db.get(Employee, person) is not None
