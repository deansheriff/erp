"""The inbox, quiet hours and phone pushes (Phase 14a, ADR 0036)."""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.db import session_scope
from app.core.errors import ValidationFailed
from app.identity import service as identity
from app.identity.models import User, UserSession
from app.modules.leave import service as leave
from app.notifications import push, service
from app.notifications.models import Notification
from tests.hr.conftest import Hr
from tests.leave.conftest import leave_type

pytestmark = pytest.mark.db

YEAR = clock.today().year + 1
MON = date(YEAR, 3, 2) - timedelta(days=date(YEAR, 3, 2).weekday())


def _mine(hr: Hr, who: str) -> list[Notification]:
    return list(
        hr.db.scalars(
            select(Notification)
            .where(Notification.user_id == hr.org.users[who])
            .order_by(Notification.created_at)
        )
    )


def test_a_leave_request_notifies_its_deciders_and_the_decision_its_requester(
    staff: Hr,
) -> None:
    db = staff.db
    request_id = leave.request_leave(
        db,
        staff.actor("Efe"),
        staff.employee("Efe"),
        leave_type_id=leave_type(db, "annual").id,
        start=MON,
        end=MON + timedelta(days=2),
    )
    [waiting] = _mine(staff, "Gbenga")  # Efe's acting manager decides
    assert waiting.kind == "approval"
    assert waiting.title == "Leave request from Efe Test"
    assert waiting.link == f"/leave/approvals?selected={request_id}"
    assert not _mine(staff, "Efe")  # nobody is told about their own request
    leave.decide(db, staff.actor("Gbenga"), request_id, approve=True)
    [decided] = _mine(staff, "Efe")
    assert (decided.kind, decided.title) == ("decision", "Your leave request was approved")


def _lagos(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 1, hour, minute, tzinfo=UTC) - timedelta(hours=1)  # UTC+1


def test_quiet_hours_may_run_past_midnight() -> None:
    prefs = service.Preferences(True, time(21, 0), time(7, 0))
    assert service.in_quiet_hours(prefs, _lagos(22))
    assert service.in_quiet_hours(prefs, _lagos(6, 59))
    assert not service.in_quiet_hours(prefs, _lagos(7))
    assert not service.in_quiet_hours(service.Preferences(False, time(21), time(7)), _lagos(22))


def test_quiet_hours_need_both_times(staff: Hr) -> None:
    with pytest.raises(ValidationFailed) as exc:
        service.save_preferences(staff.db, staff.actor("Efe"), enabled=True, start="21:00", end="")
    assert "quiet_end" in (exc.value.field_errors or {})


class FakeExpo:
    def __init__(self, error: str | None = None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.error = error

    def __call__(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.sent += messages
        if self.error:
            return [{"status": "error", "details": {"error": self.error}} for _ in messages]
        return [{"status": "ok", "id": str(uuid.uuid4())} for _ in messages]


def _admin(installed: Any) -> uuid.UUID:
    with session_scope() as db:
        return db.scalars(select(User.id).where(User.email == installed.admin_email)).one()


def _phone(user_id: uuid.UUID) -> None:
    with session_scope() as db:
        raw = identity.create_device_session(
            db, user_id, device_name="Pixel 8", mfa_satisfied=True, ip=None, user_agent=None
        )
        db.flush()
        actor = identity.resolve_device_session(db, raw)
        assert actor is not None
        identity.set_push_token(db, actor, "ExponentPushToken[abc123]")


def _note(user_id: uuid.UUID, title: str = "Your leave request was approved") -> uuid.UUID:
    with session_scope() as db:
        service.notify(db, [user_id], "decision", title, context="8 Dec")
        db.flush()
        return db.scalars(
            select(Notification.id)
            .where(Notification.user_id == user_id, Notification.push_state == "pending")
            .order_by(Notification.created_at.desc())
        ).first()  # type: ignore[return-value]


def _state(notification_id: uuid.UUID) -> str:
    with session_scope() as db:
        row = db.get(Notification, notification_id)
        assert row is not None
        return row.push_state


def test_pushes_go_to_signed_in_phones_with_who_and_what_only(installed: Any) -> None:
    user_id = _admin(installed)
    fake = FakeExpo()
    push.set_sender(fake)
    try:
        no_phone = _note(user_id)
        push.push_pending()
        assert _state(no_phone) == "none"  # no phone yet: it just waits in the inbox
        _phone(user_id)
        sent = _note(user_id)
        assert push.push_pending() == 1
        assert _state(sent) == "sent"
        [message] = fake.sent
        assert message["to"] == "ExponentPushToken[abc123]"
        assert (message["title"], message["body"]) == ("Your leave request was approved", "8 Dec")
        with session_scope() as db:
            actor = identity.actor_for_user(db, user_id)
            assert actor is not None
            service.save_preferences(db, actor, enabled=True, start="00:00", end="23:59")
        held = _note(user_id)
        push.push_pending()
        assert _state(held) == "held"
    finally:
        push.set_sender(None)


def test_a_phone_that_removed_the_app_loses_its_token(installed: Any) -> None:
    user_id = _admin(installed)
    _phone(user_id)
    push.set_sender(FakeExpo(error="DeviceNotRegistered"))
    try:
        failed = _note(user_id)
        push.push_pending()
        assert _state(failed) == "failed"
        with session_scope() as db:
            tokens = db.scalars(
                select(UserSession.push_token).where(UserSession.kind == "device")
            ).all()
        assert list(tokens) == [None]
    finally:
        push.set_sender(None)
