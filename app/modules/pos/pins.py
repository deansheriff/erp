"""Supervisors' POS PINs (ADR 0037). A supervisor sets their own PIN while signed in;
it is hashed with argon2 like passwords. At the till the PIN approves discounts, price
overrides, voids, refunds and shift counts (15b, 15c). Wrong tries lock the PIN for a
while, and every try is audited."""

import itertools
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.authz import engine
from app.core import clock
from app.core.errors import ValidationFailed
from app.identity import passwords
from app.identity.schemas import Actor
from app.modules.pos import common
from app.modules.pos.models import SupervisorPin

MIN_DIGITS, MAX_DIGITS = 4, 6


def problems(pin: str) -> str | None:
    """Why a PIN can't be used, or None. Refuses repeated digits and straight runs."""
    if not pin.isdigit() or not MIN_DIGITS <= len(pin) <= MAX_DIGITS:
        return f"Use {MIN_DIGITS} to {MAX_DIGITS} digits."
    if len(set(pin)) == 1:
        return "Don't repeat one digit."
    steps = {int(b) - int(a) for a, b in itertools.pairwise(pin)}
    if steps in ({1}, {-1}):
        return "Don't use a run like 1234 or 4321."
    return None


@dataclass(frozen=True, slots=True)
class PinStatus:
    is_set: bool
    set_at: datetime | None
    last_used_at: datetime | None
    locked_until: datetime | None

    @property
    def is_locked(self) -> bool:
        return bool(self.locked_until and self.locked_until > clock.now())


def status(db: Session, actor: Actor) -> PinStatus:
    common.require(db, actor, common.SUPERVISE)
    row = db.get(SupervisorPin, actor.user_id)
    if row is None:
        return PinStatus(False, None, None, None)
    return PinStatus(True, row.set_at, row.last_used_at, row.locked_until)


def set_pin(db: Session, actor: Actor, *, pin: str, again: str) -> None:
    """Set or change the actor's own PIN. Changing it lifts any lock."""
    common.require(db, actor, common.SUPERVISE)
    errors: dict[str, str] = {}
    problem = problems(pin)
    if problem:
        errors["pin"] = problem
    elif pin != again:
        errors["pin_again"] = "The two PINs don't match."
    if errors:
        raise ValidationFailed(field_errors=errors)
    row = db.get(SupervisorPin, actor.user_id)
    changed = row is not None
    if row is None:
        row = SupervisorPin(user_id=actor.user_id, pin_hash="")
        db.add(row)
    row.pin_hash = passwords.hash_password(pin)
    row.set_at, row.failed_tries, row.locked_until = clock.now(), 0, None
    db.flush()
    record_by(
        db,
        actor,
        "pos.pin.change" if changed else "pos.pin.set",
        entity_type="user",
        entity_id=str(actor.user_id),
    )


def verify(db: Session, supervisor_id: uuid.UUID, pin: str, *, asked_by: Actor) -> str | None:
    """Check a supervisor's PIN typed on someone else's till. Returns why it doesn't
    approve (not a supervisor, no PIN, locked, wrong, or the supervisor is the person
    asking), or None when it does. Like sign-in, it returns rather than raises, so the
    request commits the failed-try count and its audit entry; callers check the PIN
    before, and outside, the savepoint of the action it approves."""
    if supervisor_id == asked_by.user_id:
        return "Another supervisor approves this, not you."
    if not engine.check(db, supervisor_id, common.SUPERVISE):
        return "That person can't approve at the till."
    row = db.get(SupervisorPin, supervisor_id)
    if row is None:
        return "That supervisor hasn't set a PIN yet."
    now = clock.now()
    if row.locked_until and row.locked_until > now:
        return "That PIN is locked after too many wrong tries. Try again later."
    if not passwords.verify_password(row.pin_hash, pin):
        settings = common.settings(db)
        row.failed_tries += 1
        locked = row.failed_tries >= settings.pin_max_tries
        if locked:
            row.failed_tries = 0
            row.locked_until = now + timedelta(minutes=settings.pin_lock_minutes)
        db.flush()
        record_by(
            db,
            asked_by,
            "pos.pin.locked" if locked else "pos.pin.wrong",
            entity_type="user",
            entity_id=str(supervisor_id),
        )
        return "Wrong PIN. It's locked for a while now." if locked else "Wrong PIN."
    row.failed_tries, row.locked_until, row.last_used_at = 0, None, now
    db.flush()
    return None
