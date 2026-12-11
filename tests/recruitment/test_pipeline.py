"""The pipeline (ADR 0040, 17c): who sees a job's applicants, moving them, rejecting with
the delayed and holdable email, notes, HR-only answers, new-application notices and the
candidate's withdraw link."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.files import service as files
from app.mail.models import MailOutbox
from app.modules.recruitment import jobs, pipeline
from app.modules.recruitment.models import Application, RejectionEmail
from app.notifications.models import Notification
from tests.recruitment.conftest import Rec
from tests.recruitment.test_careers import _answers, _apply, _published

pytestmark = pytest.mark.db


def _one(rec: Rec) -> Application:
    return rec.db.scalars(select(Application).order_by(Application.number)).first()  # type: ignore[return-value]


def test_who_sees_a_jobs_applicants(rec: Rec) -> None:
    job = _published(rec)  # from Bola's requisition: Bola is the hiring manager
    _apply(rec, job)
    _apply(rec, job, email="tunde@example.com", answers=_answers(job, rec, years="1"))
    for who in ("Dayo", "Bola"):
        _, rows = pipeline.applicants(rec.db, rec.actor(who), job.id)
        assert len(rows) == 2, who
    with pytest.raises(NotFound):  # Efe isn't HR or the hiring manager
        pipeline.applicants(rec.db, rec.actor("Efe"), job.id)
    counts = pipeline.counts(rec.db, job.id)
    assert (counts["all"], counts["applied"], counts["rejected"]) == (2, 1, 1)
    _, knocked = pipeline.applicants(rec.db, rec.actor("Dayo"), job.id, tab="rejected")
    assert [r.knocked_out for r in knocked] == [True]
    assert pipeline.applicants(rec.db, rec.actor("Dayo"), job.id, search="tunde")[1][
        0
    ].app.email == ("tunde@example.com")


def test_hiring_manager_is_told_of_each_application_that_passes(rec: Rec) -> None:
    job = _published(rec)
    _apply(rec, job)
    _apply(rec, job, email="out@example.com", answers=_answers(job, rec, lagos="no"))
    told = rec.db.scalars(
        select(Notification.title).where(Notification.user_id == rec.hr.org.users["Bola"])
    ).all()
    assert told.count("New application for Accounts Officer") == 1


def test_moving_rejecting_and_moving_back(rec: Rec) -> None:
    job = _published(rec)
    _apply(rec, job)
    app = _one(rec)
    d = rec.actor("Dayo")
    pipeline.move(rec.db, d, app.id, to="screening")
    assert (app.stage, app.status) == ("screening", "active")
    with pytest.raises(ValidationFailed):  # Offer comes through offers (17e)
        pipeline.move(rec.db, d, app.id, to="offer")
    with pytest.raises(ValidationFailed):  # rejecting needs a reason from the settings
        pipeline.move(rec.db, d, app.id, to="rejected", reason="Bad vibes")
    pipeline.move(rec.db, d, app.id, to="rejected", reason="Position filled")
    assert (app.stage, app.status, app.rejection_reason) == (
        "screening",
        "rejected",
        "Position filled",
    )
    email = rec.db.scalars(select(RejectionEmail)).one()
    assert email.status == "waiting" and email.subject == "Your application for Accounts Officer"
    assert email.body.startswith("Dear Ngozi,") and "{" not in email.body
    assert email.send_at > clock.now() + timedelta(days=1, hours=23)
    with pytest.raises(Conflict):
        pipeline.move(rec.db, d, app.id, to="rejected", reason="Position filled")
    pipeline.move(rec.db, d, app.id, to="interview")
    assert app.status == "active" and email.status == "cancelled"
    pipeline.move(rec.db, rec.actor("Bola"), app.id, to="withdrawn", reason="Took another job")
    assert app.status == "withdrawn"
    with pytest.raises(NotFound):  # Efe can't see it, so can't move it
        pipeline.move(rec.db, rec.actor("Efe"), app.id, to="screening")
    history = pipeline.candidate(rec.db, d, app.id).history
    assert [(h.change.to_stage, h.change.to_status) for h in history] == [
        ("applied", "active"),
        ("screening", "active"),
        ("screening", "rejected"),
        ("interview", "active"),
        ("interview", "withdrawn"),
    ]
    assert history[0].by is None and history[1].by == "Dayo Test"


def test_the_rejection_email_waits_can_be_held_edited_and_is_sent(rec: Rec) -> None:
    job = _published(rec)
    _apply(rec, job)
    app = _one(rec)
    d = rec.actor("Dayo")
    pipeline.move(rec.db, d, app.id, to="rejected", reason="Other")
    with pytest.raises(PermissionDenied):  # the hiring manager can't hold or edit it
        pipeline.hold(rec.db, rec.actor("Bola"), app.id, held=True)
    pipeline.hold(rec.db, d, app.id, held=True)
    email = rec.db.scalars(select(RejectionEmail)).one()
    email.send_at = clock.now() - timedelta(minutes=1)
    assert pipeline.send_due(rec.db) == 0 and email.status == "held"
    pipeline.edit_email(
        rec.db, d, app.id, subject="About your application", body="Dear Ngozi, sorry."
    )
    pipeline.hold(rec.db, d, app.id, held=False)
    assert pipeline.send_due(rec.db) == 1 and email.status == "sent"
    sent = rec.db.scalars(
        select(MailOutbox).where(MailOutbox.template == "recruitment_rejection")
    ).one()
    assert (sent.to_address, sent.subject) == ("ngozi@example.com", "About your application")
    assert "Dear Ngozi, sorry." in sent.body_text
    pipeline.move(rec.db, d, app.id, to="screening")
    pipeline.move(rec.db, d, app.id, to="rejected", reason="Other")
    assert email.status == "sent"  # told once; not again


def test_hr_only_answers_notes_and_the_new_marker(rec: Rec) -> None:
    job = _published(rec)
    _apply(rec, job)
    app = _one(rec)
    assert app.viewed_at is None
    assert jobs.list_jobs(rec.db, rec.actor("Dayo"), tab="all")[0].new_applicants == 1
    bola = pipeline.candidate(rec.db, rec.actor("Bola"), app.id)
    assert not bola.sees_pay and bola.hidden_answers == 1 and len(bola.answers) == 2
    assert app.viewed_at is not None
    assert jobs.list_jobs(rec.db, rec.actor("Dayo"), tab="all")[0].new_applicants == 0
    dayo = pipeline.candidate(rec.db, rec.actor("Dayo"), app.id)
    assert dayo.sees_pay and dayo.hidden_answers == 0 and len(dayo.answers) == 3
    assert dayo.cv is not None and dayo.next_stage == ("screening", "Screening")
    pipeline.add_note(rec.db, rec.actor("Bola"), app.id, "Strong on the phone.")
    with pytest.raises(ValidationFailed):
        pipeline.add_note(rec.db, rec.actor("Bola"), app.id, "  ")
    notes = pipeline.candidate(rec.db, rec.actor("Dayo"), app.id).notes
    assert [(n.author, n.note.text) for n in notes] == [("Bola Test", "Strong on the phone.")]


def test_the_hiring_manager_opens_the_cv_and_others_dont(rec: Rec) -> None:
    job = _published(rec)
    _apply(rec, job)
    app = _one(rec)
    assert app.cv_file_id is not None
    with pytest.raises(Conflict, match="still being checked"):  # allowed; not scanned yet
        files.open_for_download(rec.db, rec.actor("Bola"), app.cv_file_id)
    with pytest.raises(NotFound):
        files.open_for_download(rec.db, rec.actor("Efe"), app.cv_file_id)


def test_other_applications_by_the_same_email(rec: Rec) -> None:
    first = _published(rec)
    second_id = jobs.save(rec.db, rec.actor("Dayo"), None, rec.job_input(title="Payables Clerk"))
    jobs.publish(rec.db, rec.actor("Dayo"), second_id)
    second = rec.db.get(type(first), second_id)
    assert second is not None
    _apply(rec, first)
    careers_answers: dict[str, str] = {}
    from app.modules.recruitment import careers
    from app.modules.recruitment.careers import ApplyInput, Upload

    careers.apply(
        rec.db,
        second.slug,
        ApplyInput(
            "Ngozi",
            "Eze",
            "ngozi@example.com",
            "0803 123 4567",
            "",
            "",
            careers_answers,
            True,
            False,
            Upload("cv.pdf", "application/pdf", b"%PDF-1.7\n"),
            None,
        ),
        address="198.51.100.9",
    )
    app = _one(rec)
    others = pipeline.candidate(rec.db, rec.actor("Dayo"), app.id).others
    assert [o.job_title for o in others] == ["Payables Clerk"]
    assert pipeline.candidate(rec.db, rec.actor("Bola"), app.id).others == []  # not Bola's job


def test_the_candidate_withdraws_with_their_private_link(rec: Rec) -> None:
    job = _published(rec)
    received = _apply(rec, job)
    assert received is not None and received.withdraw_token
    app = _one(rec)
    pipeline.move(rec.db, rec.actor("Dayo"), app.id, to="rejected", reason="Other")
    pipeline.move(rec.db, rec.actor("Dayo"), app.id, to="screening")
    token = received.withdraw_token
    tampered = token[:-1] + ("1" if token.endswith("0") else "0")
    with pytest.raises(NotFound):
        pipeline.withdrawal(rec.db, tampered)
    with pytest.raises(NotFound):
        pipeline.withdrawal(rec.db, "nonsense")
    assert pipeline.withdrawal(rec.db, received.withdraw_token).status == "active"
    done = pipeline.withdraw_by_candidate(rec.db, received.withdraw_token, "Took another offer")
    assert done.status == "withdrawn" and app.status == "withdrawn"
    assert app.withdrawn_note == "Took another offer"
    again = pipeline.withdraw_by_candidate(rec.db, received.withdraw_token, "")
    assert again.status == "withdrawn"
