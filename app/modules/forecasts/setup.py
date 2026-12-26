"""The forecasts' figures as Checks → Settings shows and saves them (ADR 0043, 20b). The
checks module checks who may, and records the change."""

from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import ValidationFailed
from app.core.money import parse_money
from app.modules.forecasts import common
from app.modules.forecasts.models import ForecastSettings

# Whole numbers: (smallest, largest, the unit in the message)
WHOLE = {
    "use_days": (14, 365, "days"),
    "lead_days": (1, 365, "days"),
    "spare_days": (0, 365, "days"),
    "cover_days": (1, 365, "days"),
    "till_weeks": (1, 52, "weeks"),
    "skip_days": (1, 365, "days"),
    "remit_day": (1, 28, "for the day of the month"),
    "later_by": (1, 365, "days"),
    "halve_after": (1, 365, "days"),
    "over_by": (1, 500, "percent"),
    "finish_by": (1, 365, "days"),
}
MAX_TIMES = Decimal(100)


def _whole(text: str, key: str, errors: dict[str, str]) -> int:
    low, high, unit = WHOLE[key]
    text = text.strip()
    if not text.isdecimal() or not low <= int(text) <= high:
        errors[key] = f"Enter {low} to {high} {unit}."
        return low
    return int(text)


def _times(text: str, errors: dict[str, str]) -> Decimal:
    try:
        value = Decimal(text.strip())
    except InvalidOperation:
        value = Decimal(0)
    if not value.is_finite() or not 0 < value <= MAX_TIMES or value != round(value, 2):
        errors["limit_times"] = "Enter a number above zero, like 1.5."
    return value


def parse(values: dict[str, str], keys: tuple[str, ...]) -> tuple[dict[str, Any], dict[str, str]]:
    """(the new figures, what's wrong) for the given ones."""
    errors: dict[str, str] = {}
    new: dict[str, Any] = {}
    for key in keys:
        text = values.get(key, "")
        if key == "limit_times":
            new[key] = _times(text, errors)
        elif key == "floor":
            try:
                new[key] = parse_money(text, key, blank=True)
            except ValidationFailed as exc:
                errors.update(exc.field_errors or {})
        else:
            new[key] = _whole(text, key, errors)
    return new, errors


def as_form(row: ForecastSettings) -> dict[str, str]:
    return {
        **{key: str(getattr(row, key)) for key in WHOLE},
        "limit_times": f"{row.limit_times.normalize():f}",
        "floor": f"{row.floor:,.2f}".removesuffix(".00") if row.floor is not None else "",
    }


def apply(db: Session, new: dict[str, Any]) -> dict[str, Any]:
    """Stores them and returns the old values."""
    row = common.settings(db)
    before = {key: getattr(row, key) for key in new}
    for key, value in new.items():
        setattr(row, key, value)
    db.flush()
    return before
