"""Check settings (ADR 0043): turning checks on or off, and the numbers they use."""

from datetime import datetime, time
from decimal import Decimal
from typing import Any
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
from app.modules.forecasts import service as forecasts

TABS = {
    "money": "Money",
    "stock": "Stock",
    "customers": "Customers",
    "projects": "Projects",
    "cash": "Cash",
}
# Each tab's switches, and the forecasts' own figures it holds. Saving a tab changes only
# that tab, with the main switch and the morning message above them all.
SWITCHES = {
    "money": ("bill_on", "bank_on", "round_on", "repeat_on", "hours_on"),
    "stock": ("stock_on",),
    "customers": ("late_on", "limit_on"),
    "projects": ("over_on", "finish_on"),
    "cash": ("cash_on",),
}
FIGURES: dict[str, tuple[str, ...]] = {
    "money": (),
    "stock": ("use_days", "lead_days", "spare_days", "cover_days"),
    "customers": ("later_by", "limit_times", "halve_after"),
    "projects": ("over_by", "finish_by"),
    "cash": ("floor", "till_weeks", "skip_days", "remit_day"),
}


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


def as_form(db: Session, row: CheckSettings) -> dict[str, str]:
    """The settings as the form shows them."""
    switches = ("enabled", *(key for keys in SWITCHES.values() for key in keys))
    return {
        **{key: "on" for key in switches if getattr(row, key)},
        "bill_days": str(row.bill_days),
        "bank_days": str(row.bank_days),
        "round_from": _plain(row.round_from),
        "round_step": _plain(row.round_step),
        **{key: f"{getattr(row, key):%H:%M}" for key in ("hours_from", "hours_to", "message_at")},
        **forecasts.setup.as_form(forecasts.settings(db)),
    }


def _plain(amount: Decimal) -> str:
    return f"{amount:,.2f}".removesuffix(".00")


def _money(values: dict[str, str], errors: dict[str, str]) -> dict[str, Any]:
    new = {
        "bill_days": _days(values, "bill_days", errors),
        "bank_days": _days(values, "bank_days", errors),
        "round_from": _amount(values, "round_from", errors),
        "round_step": _amount(values, "round_step", errors),
        "hours_from": _time(values, "hours_from", errors),
        "hours_to": _time(values, "hours_to", errors),
    }
    if not {"hours_from", "hours_to"} & set(errors) and new["hours_from"] == new["hours_to"]:
        errors["hours_to"] = "The two times must be different."
    return new


def save(db: Session, actor: Actor, values: dict[str, str], *, tab: str = "money") -> str:
    """Saves one tab, with the main switch and the morning message; returns "on" or "off"
    when checks were switched, otherwise "saved"."""
    common.require(db, actor, common.SETTINGS)
    row = common.settings(db)
    errors: dict[str, str] = {}
    new: dict[str, Any] = {
        "enabled": bool(values.get("enabled")),
        **{key: bool(values.get(key)) for key in SWITCHES[tab]},
        "message_at": _time(values, "message_at", errors),
    }
    if tab == "money":
        new.update(_money(values, errors))
    figures, wrong = forecasts.setup.parse(values, FIGURES[tab])
    errors.update(wrong)
    if errors:
        raise ValidationFailed(field_errors=errors)
    before = {key: getattr(row, key) for key in new}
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
    changes = diff_changes({**before, **forecasts.setup.apply(db, figures)}, {**new, **figures})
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
