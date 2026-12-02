"""Attendance for the phone app (ADR 0036): today and clocking in or out, including a
clock event the phone stored without signal, my days by month, correction requests and,
for managers, who's in today. The attendance services do the work, as on the web."""

import uuid
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.authz.declarations import requires
from app.core import clock
from app.core.db import get_db
from app.core.errors import NotFound, ValidationFailed
from app.files import service as files
from app.files.web import ReceivedUpload, upload_body
from app.identity.schemas import Actor
from app.modules.attendance import service, settings
from app.modules.attendance.files import ATTENDANCE_PHOTO
from app.modules.attendance.schemas import DayView, OfflineEvent, Position
from app.modules.hr import service as people
from app.web.access import require_actor

api = APIRouter(prefix="/api/v1/attendance", tags=["attendance"])

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
ClockUpload = Annotated[ReceivedUpload, Depends(upload_body(ATTENDANCE_PHOTO.max_bytes))]


def _when(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _day(d: DayView) -> dict[str, Any]:
    return {
        "date": d.day.isoformat(),
        "status": d.status,
        "shift": (
            {
                "name": d.shift_name,
                "start": _when(d.scheduled_start),
                "end": _when(d.scheduled_end),
            }
            if d.scheduled
            else None
        ),
        "clock_in": _when(d.clock_in),
        "clock_out": _when(d.clock_out),
        "late_minutes": d.late_minutes,
        "early_minutes": d.early_minutes,
        "worked_minutes": d.worked_minutes,
        "overtime": (
            {"minutes": d.overtime_minutes, "status": d.overtime_status}
            if d.overtime_minutes
            else None
        ),
        "leave": d.leave,
        "leave_part": d.leave_part,
        "holiday": d.holiday,
        "photo_taken": d.photo_taken,
        "distance_m": d.in_distance_m,
        "corrected": d.corrected,
        "pending_correction": d.pending_correction,
        "offline_in": d.offline_in,
        "offline_out": d.offline_out,
    }


def _me(db: Session, actor: Actor) -> uuid.UUID:
    employee_id = people.employee_of_user(db, actor.user_id)
    if employee_id is None:
        raise NotFound()
    return employee_id


def _position(fields: dict[str, str]) -> Position | None:
    try:
        lat = Decimal(fields.get("latitude", "").strip())
        lng = Decimal(fields.get("longitude", "").strip())
    except InvalidOperation:
        return None
    if not (lat.is_finite() and lng.is_finite() and abs(lat) <= 90 and abs(lng) <= 180):
        return None
    try:
        accuracy = fields.get("accuracy", "").strip()
        metres = round(float(accuracy)) if accuracy else None
    except ValueError:
        metres = None
    return Position(round(lat, 6), round(lng, 6), metres)


def _offline(fields: dict[str, str]) -> OfflineEvent | None:
    """A clock event stored on the phone: `recorded_at` (ISO 8601 with its offset) and
    the `event_id` the phone gave it. Both or neither."""
    recorded, event = fields.get("recorded_at", "").strip(), fields.get("event_id", "").strip()
    if not recorded and not event:
        return None
    try:
        return OfflineEvent(uuid.UUID(event), datetime.fromisoformat(recorded))
    except ValueError:
        raise ValidationFailed(
            field_errors={"recorded_at": "Send the time it was recorded and its event id."}
        ) from None


@api.get("/today")
@requires("attendance.clock.use")
def today(db: Db, actor: CurrentActor) -> dict[str, Any]:
    """What the Today and Clock in screens show, including whether clocking in offline
    is allowed, so the app knows whether to keep a clock-in made without signal."""
    employee_id = _me(db, actor)
    day = service.today_for(db, employee_id)
    rules, branch = service.location_rules(db, employee_id)
    general = settings.general(db)
    geofence = bool(rules and rules.geofence_enabled)
    return {
        "day": _day(day),
        "clocked_in": service.open_record(db, employee_id) is not None,
        "branch": branch or None,
        "geofence": (
            {
                "latitude": str(rules.latitude),
                "longitude": str(rules.longitude),
                "radius_m": rules.radius_m,
            }
            if geofence and rules is not None
            else None
        ),
        "needs_photo": bool(rules and rules.require_photo) and day.record_id is None,
        "offline": {
            "allowed": general.offline_clock_in,
            "limit_hours": general.offline_limit_hours,
        },
        "server_time": clock.now().isoformat(),
    }


@api.post("/clock")
@requires("attendance.clock.use")
def clock_in_or_out(db: Db, actor: CurrentActor, upload: ClockUpload) -> dict[str, Any]:
    """Multipart: `action` (in or out), `latitude`, `longitude`, `accuracy`, an optional
    `photo`, and for a clock event stored offline, `recorded_at` and `event_id`."""
    form = upload.fields
    if upload.errors:  # e.g. a photo over the size limit
        raise ValidationFailed(field_errors={"photo": next(iter(upload.errors.values()))})
    position, offline = _position(form), _offline(form)
    action = form.get("action", "")
    photo = (upload.filename, upload.content_type, upload.data) if upload.data else None
    if action == "in":
        record_id = service.clock_in(db, actor, position=position, photo=photo, offline=offline)
    elif action == "out":
        record_id = service.clock_out(db, actor, position=position, offline=offline)
    else:
        raise ValidationFailed(field_errors={"action": "Send in or out."})
    if photo:
        files.request_scan()
    day = service.today_for(db, _me(db, actor))
    return {"record_id": str(record_id), "day": _day(day)}


@api.get("/days")
@requires("attendance.record.read")
def my_days(db: Db, actor: CurrentActor, month: str = "") -> dict[str, Any]:
    """My days in a month (`YYYY-MM`, this month by default), newest first."""
    try:
        first = date.fromisoformat(f"{month}-01") if month else clock.today().replace(day=1)
    except ValueError:
        raise ValidationFailed(field_errors={"month": "Send the month as YYYY-MM."}) from None
    days = service.timesheet(db, actor, _me(db, actor), first.year, first.month)
    today_ = clock.today()
    shown = [d for d in days if d.day <= today_]
    return {
        "month": first.strftime("%Y-%m"),
        "days": [_day(d) for d in reversed(shown)],
        "worked_minutes": sum(d.worked_minutes for d in shown),
        "late_days": sum(1 for d in shown if d.late),
    }


class CorrectionBody(BaseModel):
    day: date
    clock_in: time
    clock_out: time
    reason: str = Field(max_length=2000)


@api.post("/corrections")
@requires("attendance.correction.request")
def request_correction(db: Db, actor: CurrentActor, body: CorrectionBody) -> dict[str, str]:
    """Ask for a day's times to be corrected (my own day)."""
    correction_id = service.request_correction(
        db,
        actor,
        _me(db, actor),
        day=body.day,
        clock_in=body.clock_in,
        clock_out=body.clock_out,
        reason=body.reason,
    )
    return {"id": str(correction_id), "status": "pending"}


@api.get("/team")
@requires("attendance.record.read")
def team(db: Db, actor: CurrentActor, q: str = "") -> dict[str, Any]:
    """Who's in today, for managers: people in their scope with a shift, a clock-in or
    leave today."""
    rows = service.team_today(db, actor, q=q)
    return {
        "people": [{"name": p.name, "position": p.position, "day": _day(p.day)} for p in rows],
        "date": clock.today().isoformat(),
        "late": sum(1 for p in rows if p.day.late),
    }
