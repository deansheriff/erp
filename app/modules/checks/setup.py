"""Check settings (ADR 0043): turning checks on or off, and the numbers they use."""

from datetime import datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.audit.service import diff_changes, record_by
from app.core import clock
from app.core.config import get_settings
from app.core.errors import ValidationFailed
from app.core.money import parse_money
from app.identity.schemas import Actor
from app.modules.checks import common
from app.modules.checks.models import CheckSettings

SWITCHES = ("bill_on", "bank_on", "round_on", "repeat_on", "hours_on")
FIELDS = (
    "enabled",
    *SWITCHES,
    "bill_days",
    "bank_days",
    "round_from",
    "round_step",
    "hours_from",
    "hours_to",
    "message_at",
)


def _days(values: dict[str, str], key: str, errors: dict[str, str]) -> int:
    text = values.get(key, "").strip()
    if not text.isdecimal() or not 1 <= int(text) <= 365:
        errors[key] = "Enter 1 to 365 days."
        return 0
    return int(text)


def _amount(values: dict[str, str], key: str, errors: dict[str, str]) -> Decimal:
    try:
        amount = parse_money(values.get(key, ""), key)
    except ValidationFailed as exc:
        errors.update(exc.field_errors or {})
        return Decimal(0)
    if not amount:
        errors[key] = "Enter an amount above zero."
        return Decimal(0)
    return amount


def _time(values: dict[str, str], key: str, errors: dict[str, str]) -> time:
    try:
        found = time.fromisoformat(values.get(key, "").strip())
    except ValueError:
        errors[key] = "Enter a time, like 22:00."
        return time(0)
    return found.replace(second=0, microsecond=0, tzinfo=None)


def as_form(row: CheckSettings) -> dict[str, str]:
    """The settings as the form shows them."""
    return {
        **{key: "on" for key in ("enabled", *SWITCHES) if getattr(row, key)},
        "bill_days": str(row.bill_days),
        "bank_days": str(row.bank_days),
        "round_from": _plain(row.round_from),
        "round_step": _plain(row.round_step),
        **{key: f"{getattr(row, key):%H:%M}" for key in ("hours_from", "hours_to", "message_at")},
    }


def _plain(amount: Decimal) -> str:
    return f"{amount:,.2f}".removesuffix(".00")


def save(db: Session, actor: Actor, values: dict[str, str]) -> str:
    """Saves them; returns "on" or "off" when checks were switched, otherwise "saved"."""
    common.require(db, actor, common.SETTINGS)
    row = common.settings(db)
    errors: dict[str, str] = {}
    new = {
        "enabled": bool(values.get("enabled")),
        **{key: bool(values.get(key)) for key in SWITCHES},
        "bill_days": _days(values, "bill_days", errors),
        "bank_days": _days(values, "bank_days", errors),
        "round_from": _amount(values, "round_from", errors),
        "round_step": _amount(values, "round_step", errors),
        "hours_from": _time(values, "hours_from", errors),
        "hours_to": _time(values, "hours_to", errors),
        "message_at": _time(values, "message_at", errors),
    }
    if not {"hours_from", "hours_to"} & set(errors) and new["hours_from"] == new["hours_to"]:
        errors["hours_to"] = "The two times must be different."
    if errors:
        raise ValidationFailed(field_errors=errors)
    before = {key: getattr(row, key) for key in FIELDS}
    if new["enabled"] and not row.enabled:
        # From the start of today, so older records don't arrive as a flood of warnings.
        zone = ZoneInfo(get_settings().timezone)
        row.since = datetime.combine(clock.today(), time.min, tzinfo=zone)
        local_now = common.local(clock.now()).time()
        # The first message comes the next morning, not in the middle of today.
        passed = isinstance(new["message_at"], time) and local_now >= new["message_at"]
        row.message_on = clock.today() if passed else None
    for key, value in new.items():
        setattr(row, key, value)
    db.flush()
    changes = diff_changes(before, new)
    if changes:
        record_by(
            db,
            actor,
            "checks.settings.update",
            entity_type="check_settings",
            entity_id="1",
            changes=changes,
        )
    if before["enabled"] == new["enabled"]:
        return "saved"
    return "on" if new["enabled"] else "off"
