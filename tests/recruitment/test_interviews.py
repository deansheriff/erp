"""Interviews and scorecards (ADR 0040, 17d): booking with a panel and calendar emails,
changes and cancellations, the candidate's "can't make it", reminders, what the panel
sees, and scorecards."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.files import service as files
from app.mail.models import MailOutbox
from app.modules.recruitment import interviews, pipeline
from app.modules.recruitment.interviews import InterviewInput, ScorecardInput
from app.modules.recruitment.models import Application, Interview
from app.notifications.models import Notification
from tests.recruitment.conftest import Rec
from tests.recruitment.test_careers import _apply, _published

pytestmark = pytest.mark.db


def _setup(rec: Rec) -> Application:
    job = _published(rec)  # Bola is the hiring manager
    _apply(rec, job)
    return rec.db.scalars(select(Application)).one()


def _input(
    rec: Rec, *, days: int = 3, panel: tuple[str, ...] = ("Bola", "Efe"), **kw: str
) -> InterviewInput:
    day = (clock.today() + timedelta(days=days)).isoformat()
    values = {
        "day": day,
        "time": "10:00",
        "minutes": "60",
        "mode": "video",
        "place": "",
        "video_link": "https://meet.example.com/abc",
        "message": "Please have your CV to hand.",
        **kw,
    }
    return InterviewInput(panel=[str(rec.employee(p)) for p in panel], **values)  # type: ignore[arg-type]


def _mails(rec: Rec) -> list[MailOutbox]:
    return list(
        rec.db.scalars(
            select(MailOutbox)
            .where(MailOutbox.template == "recruitment_interview")
            .order_by(MailOutbox.id)  # UUIDv7: in the order they were queued
        )
    )


def test_booking_emails_the_panel_and_the_candidate(rec: Rec) -> None:
    app = _setup(rec)
    with pytest.raises(NotFound):  # Efe can't see the candidate, let alone book
        interviews.book(rec.db, rec.actor("Efe"), app.id, _input(rec))
    for bad, key in (
        (_input(rec, days=-1), "day"),
        (_input(rec, minutes="20"), "minutes"),
        (_input(rec, video_link="meet.example.com"), "video_link"),
        (_input(rec, mode="in_person"), "place"),
        (_input(rec, panel=()), "panel"),
    ):
        with pytest.raises(ValidationFailed) as exc:
            interviews.book(rec.db, rec.actor("Bola"), app.id, bad)
        assert key in (exc.value.field_errors or {}), key
    interview_id = interviews.book(rec.db, rec.actor("Bola"), app.id, _input(rec))
    mails = _mails(rec)
    assert sorted(m.to_address for m in mails) == [
        "bola@adeyemiholdings.ng",
        "efe@adeyemiholdings.ng",
        "ngozi@example.com",
    ]
    candidate = next(m for m in mails if m.to_address == "ngozi@example.com")
    assert candidate.subject.startswith("Your interview for Accounts Officer at ")
    assert (
        candidate.attachment_name == "interview.ics"
        and candidate.attachment_type == "text/calendar"
    )
    ics = (candidate.attachment_data or b"").decode()
    assert (
        f"UID:{interview_id}@kxmeleon" in ics and "SEQUENCE:0" in ics and "STATUS:CONFIRMED" in ics
    )
    assert (
        "/careers/interview/" in candidate.body_text
        and "Please have your CV" in candidate.body_text
    )
    panel_mail = next(m for m in mails if m.to_address == "efe@adeyemiholdings.ng")
    assert f"/hr/recruitment/interviews/{interview_id}" in panel_mail.body_text
    told = rec.db.scalars(
        select(Notification.title).where(Notification.user_id == rec.hr.org.users["Efe"])
    ).all()
    assert "You're interviewing Ngozi Eze" in told


def test_the_panel_sees_only_their_candidate_and_opens_the_cv(rec: Rec) -> None:
    app = _setup(rec)
    interview_id = interviews.book(rec.db, rec.actor("Bola"), app.id, _input(rec))
    v = interviews.view(rec.db, rec.actor("Efe"), interview_id)
    assert v.on_panel and not v.sees_all and v.can_score
    assert [a.question for a in v.answers] == ["Years of experience?", "Do you live in Lagos?"]
    assert v.criteria == ["Skills", "Experience"]
    with pytest.raises(NotFound):  # Efe still can't open the candidate page itself
        pipeline.candidate(rec.db, rec.actor("Efe"), app.id)
    with pytest.raises(NotFound):
        interviews.view(rec.db, rec.actor("Femi"), interview_id)
    assert app.cv_file_id is not None
    with pytest.raises(Conflict, match="still being checked"):  # allowed, not scanned yet
        files.open_for_download(rec.db, rec.actor("Efe"), app.cv_file_id)
    with pytest.raises(NotFound):
        files.open_for_download(rec.db, rec.actor("Femi"), app.cv_file_id)
    assert [u.candidate for u in interviews.mine_upcoming(rec.db, rec.actor("Efe"))] == [
        "Ngozi Eze"
    ]
    assert interviews.mine_upcoming(rec.db, rec.actor("Femi")) == []


def test_scorecards_hide_others_until_you_submit_and_lock_when_the_candidate_moves(
    rec: Rec,
) -> None:
    app = _setup(rec)
    interview_id = interviews.book(rec.db, rec.actor("Bola"), app.id, _input(rec))
    good = ScorecardInput({"Skills": "4", "Experience": "5"}, {"Skills": "Sharp"}, "yes", "Hire.")
    with pytest.raises(ValidationFailed) as exc:
        interviews.submit(
            rec.db, rec.actor("Efe"), interview_id, ScorecardInput({"Skills": "9"}, {}, "maybe", "")
        )
    assert {"score_0", "score_1", "recommendation"} <= set(exc.value.field_errors or {})
    with pytest.raises(PermissionDenied):  # Dayo (HR) isn't on the panel
        interviews.submit(rec.db, rec.actor("Dayo"), interview_id, good)
    interviews.submit(rec.db, rec.actor("Bola"), interview_id, good)
    efe = interviews.view(rec.db, rec.actor("Efe"), interview_id)
    assert not efe.sees_all and efe.cards == []
    interviews.submit(
        rec.db,
        rec.actor("Efe"),
        interview_id,
        ScorecardInput({"Skills": "2", "Experience": "3"}, {}, "no", ""),
    )
    efe = interviews.view(rec.db, rec.actor("Efe"), interview_id)
    assert efe.sees_all and len(efe.cards) == 2
    assert dict(efe.averages) == {"Skills": 3.0, "Experience": 4.0}
    assert efe.tally["yes"] == 1 and efe.tally["no"] == 1
    interviews.submit(  # still at the same stage: it can change
        rec.db,
        rec.actor("Efe"),
        interview_id,
        ScorecardInput({"Skills": "3", "Experience": "3"}, {}, "yes", ""),
    )
    pipeline.move(rec.db, rec.actor("Dayo"), app.id, to="interview")
    assert not interviews.view(rec.db, rec.actor("Efe"), interview_id).can_score
    with pytest.raises(Conflict):
        interviews.submit(rec.db, rec.actor("Efe"), interview_id, good)
    hr = interviews.view(rec.db, rec.actor("Dayo"), interview_id)
    assert hr.sees_all and not hr.on_panel and len(hr.cards) == 2


def test_changing_and_cancelling_send_updates(rec: Rec) -> None:
    app = _setup(rec)
    interview_id = interviews.book(rec.db, rec.actor("Bola"), app.id, _input(rec))
    before = len(_mails(rec))
    interviews.reschedule(
        rec.db,
        rec.actor("Dayo"),
        interview_id,
        _input(rec, days=4, panel=("Bola", "Femi"), mode="in_person", place="Ikeja, room 2"),
    )
    interview = rec.db.get(Interview, interview_id)
    assert interview is not None and interview.sequence == 1 and interview.mode == "in_person"
    new = _mails(rec)[before:]
    by_address = {m.to_address: m for m in new}
    assert set(by_address) == {
        "ngozi@example.com",
        "bola@adeyemiholdings.ng",
        "femi@adeyemiholdings.ng",
        "efe@adeyemiholdings.ng",
    }
    assert "cancelled" in by_address["efe@adeyemiholdings.ng"].subject  # taken off the panel
    assert "changed" in by_address["ngozi@example.com"].subject
    assert b"SEQUENCE:1" in (by_address["ngozi@example.com"].attachment_data or b"")
    interviews.cancel(rec.db, rec.actor("Bola"), interview_id)
    assert interview.status == "cancelled" and interview.sequence == 2
    assert b"STATUS:CANCELLED" in (_mails(rec)[-1].attachment_data or b"")
    with pytest.raises(Conflict):
        interviews.cancel(rec.db, rec.actor("Bola"), interview_id)
    with pytest.raises(PermissionDenied):  # Femi is on the panel but can't manage it
        interviews.reschedule(rec.db, rec.actor("Femi"), interview_id, _input(rec))


def test_the_candidate_cant_make_it(rec: Rec) -> None:
    app = _setup(rec)
    interview_id = interviews.book(rec.db, rec.actor("Dayo"), app.id, _input(rec))
    token = interviews.interview_token(interview_id)
    with pytest.raises(NotFound):
        interviews.for_candidate(rec.db, token[:-1] + ("0" if token[-1] != "0" else "1"))
    view = interviews.for_candidate(rec.db, token)
    assert view.job_title == "Accounts Officer" and "Bola Test" in view.panel
    interviews.cant_make_it(rec.db, token, "I'm travelling that week")
    interview = rec.db.get(Interview, interview_id)
    assert interview is not None and interview.cant_make_it_note == "I'm travelling that week"
    told = set(
        rec.db.scalars(
            select(Notification.user_id).where(
                Notification.title == "Ngozi Eze can't make their interview"
            )
        )
    )
    assert told == {rec.hr.org.users["Dayo"], rec.hr.org.users["Bola"]}
    interviews.cant_make_it(rec.db, token, "again")  # only once
    assert interview.cant_make_it_note == "I'm travelling that week"


def test_reminders_go_the_day_before(rec: Rec) -> None:
    app = _setup(rec)
    interviews.book(rec.db, rec.actor("Bola"), app.id, _input(rec, days=1))
    interviews.book(rec.db, rec.actor("Bola"), app.id, _input(rec, days=3))
    before = len(_mails(rec))
    assert interviews.remind_due(rec.db) == 1
    reminders = _mails(rec)[before:]
    assert len(reminders) == 3 and all("omorrow" in m.subject for m in reminders)
    assert interviews.remind_due(rec.db) == 0
