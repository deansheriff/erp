"""Offline clock-in and the clock-in reminder (Phase 14c, ADR 0036)."""

import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.core.errors import Conflict, ValidationFailed
from app.modules.attendance import service, settings
from app.modules.attendance.models import AttendanceRecord, OfflineClockEvent
from app.modules.attendance.schemas import OfflineEvent
from app.notifications.models import Notification
from tests.attendance.conftest import MONDAY, Crew, lagos
from tests.attendance.test_attendance import ACROSS_TOWN, _day, _geofence

pytestmark = pytest.mark.db

TUESDAY = MONDAY + timedelta(days=1)


def _allow_offline(crew: Crew, *, hours: str = "24", reminder: str | None = "15") -> None:
    settings.save_general(
        crew.hr.db,
        crew.hr.actor("Chi"),
        offline_clock_in=True,
        offline_limit_hours=hours,
        reminder_on=reminder is not None,
        reminder_minutes=reminder or "",
    )


def _event(day: date = MONDAY, hour: int = 7, minute: int = 55) -> OfflineEvent:
    return OfflineEvent(uuid.uuid4(), lagos(day, hour, minute))


def test_offline_clock_in_is_refused_while_switched_off(crew: Crew) -> None:
    crew.set_time(lagos(MONDAY, 9, 0))
    with pytest.raises(Conflict, match="switched off"):
        service.clock_in(crew.hr.db, crew.hr.actor("Efe"), position=None, offline=_event())


def test_offline_clock_events_keep_the_phones_time_and_count_once(crew: Crew) -> None:
    db = crew.hr.db
    _allow_offline(crew)
    efe = crew.hr.actor("Efe")
    arrived = _event(hour=7, minute=55)
    crew.set_time(lagos(MONDAY, 10, 0))  # the phone got signal at 10:00
    first = service.clock_in(db, efe, position=None, offline=arrived)
    assert service.clock_in(db, efe, position=None, offline=arrived) == first  # resent
    day = _day(crew, "Efe", MONDAY)
    assert day.clock_in == lagos(MONDAY, 7, 55) and not day.late
    assert day.offline_in and not day.offline_out and day.in_distance_m is None
    # The clock-out reaches the server the next morning, after the day was already
    # flagged as missing a clock-out.
    crew.set_time(lagos(TUESDAY, 7, 30))
    left = _event(hour=17, minute=5)
    assert service.clock_out(db, efe, position=None, offline=left) == first
    assert service.clock_out(db, efe, position=None, offline=left) == first
    day = _day(crew, "Efe", MONDAY)
    assert day.status == "done" and day.offline_out and day.worked_minutes == 490
    assert db.scalar(select(AttendanceRecord.source).where(AttendanceRecord.id == first)) == (
        "offline"
    )
    assert len(list(db.scalars(select(OfflineClockEvent)))) == 2
    # Someone else's event id is not theirs to reuse.
    crew.set_time(lagos(TUESDAY, 8, 0))
    with pytest.raises(Conflict, match="already been used"):
        service.clock_in(db, crew.hr.actor("Femi"), position=None, offline=arrived)


def test_offline_limits_on_time(crew: Crew) -> None:
    db = crew.hr.db
    _allow_offline(crew, hours="24")
    efe = crew.hr.actor("Efe")
    crew.set_time(lagos(TUESDAY, 8, 0))
    with pytest.raises(Conflict, match="more than 24 hours"):
        service.clock_in(db, efe, position=None, offline=_event(MONDAY, 7, 55))
    with pytest.raises(ValidationFailed) as exc:
        service.clock_in(db, efe, position=None, offline=_event(TUESDAY, 8, 30))
    assert "future" in exc.value.field_errors["recorded_at"]
    # A phone a couple of minutes fast is taken as now.
    service.clock_in(db, efe, position=None, offline=_event(TUESDAY, 8, 2))
    assert _day(crew, "Efe", TUESDAY).clock_in == lagos(TUESDAY, 8, 0)


def test_offline_clock_in_checks_the_geofence_only_with_a_location(crew: Crew) -> None:
    db = crew.hr.db
    _allow_offline(crew)
    _geofence(crew)
    crew.set_time(lagos(MONDAY, 9, 0))
    with pytest.raises(ValidationFailed) as exc:
        service.clock_in(db, crew.hr.actor("Efe"), position=ACROSS_TOWN, offline=_event())
    assert "1.0 km" in exc.value.field_errors["location"]
    service.clock_in(db, crew.hr.actor("Femi"), position=None, offline=_event())
    assert _day(crew, "Femi", MONDAY).offline_in


def test_offline_clock_in_cannot_overlap_a_later_clock_out(crew: Crew) -> None:
    db = crew.hr.db
    _allow_offline(crew)
    efe = crew.hr.actor("Efe")
    crew.set_time(lagos(MONDAY, 8, 0))
    service.clock_in(db, efe, position=None)
    crew.set_time(lagos(MONDAY, 12, 0))
    service.clock_out(db, efe, position=None)
    crew.set_time(lagos(MONDAY, 13, 0))
    with pytest.raises(Conflict, match="clocked out after that time"):
        service.clock_in(db, efe, position=None, offline=_event(hour=11))
    with pytest.raises(Conflict, match="not clocked in"):
        service.clock_out(db, efe, position=None, offline=_event(hour=12, minute=30))


def test_app_settings_are_validated_and_audited(crew: Crew) -> None:
    db = crew.hr.db
    chi = crew.hr.actor("Chi")
    for hours in ("0", "73", "many"):
        with pytest.raises(ValidationFailed) as exc:
            settings.save_general(
                db,
                chi,
                offline_clock_in=True,
                offline_limit_hours=hours,
                reminder_on=True,
                reminder_minutes="15",
            )
        assert exc.value.field_errors["offline_limit_hours"] == "Enter 1 to 72 hours."
    with pytest.raises(ValidationFailed):
        settings.save_general(
            db,
            chi,
            offline_clock_in=False,
            offline_limit_hours="24",
            reminder_on=True,
            reminder_minutes="121",
        )
    settings.save_general(
        db,
        chi,
        offline_clock_in=True,
        offline_limit_hours="72",
        reminder_on=False,
        reminder_minutes="999",  # ignored while reminders are off
    )
    row = settings.general(db)
    assert (row.offline_clock_in, row.offline_limit_hours, row.reminder_minutes) == (
        True,
        72,
        None,
    )


def test_clock_in_reminder_goes_once_to_those_not_yet_in(crew: Crew) -> None:
    db = crew.hr.db
    efe_user = crew.hr.org.users["Efe"]
    femi_user = crew.hr.org.users["Femi"]

    def reminders() -> list[Notification]:
        return list(db.scalars(select(Notification).where(Notification.kind == "reminder")))

    crew.set_time(lagos(MONDAY, 7, 40))
    service.clock_in(db, crew.hr.actor("Femi"), position=None)
    crew.set_time(lagos(MONDAY, 7, 44))
    assert service.send_clock_in_reminders(db) == 0  # 15 minutes ahead (confirm)
    crew.set_time(lagos(MONDAY, 7, 45))
    assert service.send_clock_in_reminders(db) == 1
    assert service.send_clock_in_reminders(db) == 0
    sent = reminders()
    assert [n.user_id for n in sent] == [efe_user]
    assert sent[0].title == "Time to clock in"
    assert sent[0].context == "Day shift starts at 08:00"
    assert femi_user not in {n.user_id for n in sent}
    # Switched off: nothing on Tuesday.
    _allow_offline(crew, reminder=None)
    crew.set_time(lagos(TUESDAY, 7, 50))
    assert service.send_clock_in_reminders(db) == 0
