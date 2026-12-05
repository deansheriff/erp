"""POS setup (ADR 0037): tills, tenders, discount presets, the settings row, and each
branch's POS settings, opening hours and closed dates."""

import uuid
from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationFailed
from app.identity.schemas import Actor
from app.modules.finance import service as finance
from app.modules.pos import common
from app.modules.pos.models import (
    DISCOUNT_BASES,
    DISCOUNT_SCOPES,
    RECEIPT_WIDTHS,
    TENDER_KINDS,
    BranchSettings,
    ClosedDate,
    DiscountPreset,
    OpeningHours,
    Register,
    Tender,
)
from app.org import service as org
from app.org.models import Branch

DEFAULT_CASH_ACCOUNT = "1030"
CODE_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-")


# ------------------------------------------------------------------ choices


def accounts(db: Session) -> list[finance.Account]:
    return finance.postable(db)


def cash_accounts(db: Session) -> list[finance.Account]:
    """Where till cash can sit: active asset accounts in the cash class."""
    return [a for a in finance.postable(db) if a.type == "asset" and a.cash_flow == "cash"]


def branches(db: Session, *, active_only: bool = True) -> list[Branch]:
    query = select(Branch).order_by(Branch.name)
    if active_only:
        query = query.where(Branch.is_active)
    return list(db.scalars(query))


def warehouses(db: Session) -> list[tuple[uuid.UUID, str]]:
    return finance.link().warehouses(db)


def _account(db: Session, value: str, allowed: list[finance.Account]) -> finance.Account | None:
    wanted = common.uuid_or_none(value)
    return next((a for a in allowed if a.id == wanted), None)


def _code(value: str, key: str, errors: dict[str, str]) -> str:
    code = value.strip().upper()
    if not code or len(code) > 20 or not set(code) <= CODE_CHARS:
        errors[key] = "Use up to 20 letters, numbers and dashes, like LAG-01."
    return code


def _name(value: str, key: str, errors: dict[str, str], limit: int) -> str:
    name = " ".join(value.split())
    if not name:
        errors[key] = "Enter a name."
    elif len(name) > limit:
        errors[key] = f"Keep it to {limit} characters."
    return name


# ------------------------------------------------------------------ tills


@dataclass(frozen=True, slots=True)
class RegisterInput:
    code: str
    name: str
    branch_id: str
    warehouse_id: str
    cost_centre_id: str
    receipt_width: str
    is_active: bool


@dataclass(frozen=True, slots=True)
class RegisterRow:
    register: Register
    branch: str
    warehouse: str
    cost_centre: str | None


def registers(db: Session) -> list[RegisterRow]:
    names = {b.id: b.name for b in branches(db, active_only=False)}
    stores = dict(warehouses(db))
    centres = dict(org.cost_centre_choices(db))
    return [
        RegisterRow(
            r,
            names.get(r.branch_id, ""),
            stores.get(r.warehouse_id, "Inactive warehouse"),
            centres.get(r.cost_centre_id) if r.cost_centre_id else None,
        )
        for r in db.scalars(select(Register).order_by(Register.is_active.desc(), Register.code))
    ]


def save_register(
    db: Session, actor: Actor, register_id: uuid.UUID | None, data: RegisterInput
) -> uuid.UUID:
    common.require(db, actor, common.SETTINGS)
    row = db.get(Register, register_id) if register_id else None
    if register_id and row is None:
        raise NotFound()
    errors: dict[str, str] = {}
    code = _code(data.code, "code", errors)
    name = _name(data.name, "name", errors, 80)
    branch = common.uuid_or_none(data.branch_id)
    if branch not in {b.id for b in branches(db)}:
        errors["branch_id"] = "Choose an active branch."
    warehouse = common.uuid_or_none(data.warehouse_id)
    if warehouse not in {w for w, _ in warehouses(db)}:
        errors["warehouse_id"] = "Choose an active warehouse."
    centre = common.uuid_or_none(data.cost_centre_id)
    if data.cost_centre_id and centre not in {c for c, _ in org.cost_centre_choices(db)}:
        errors["cost_centre_id"] = "Choose an active cost centre, or leave it blank."
    width = int(data.receipt_width) if data.receipt_width.isdigit() else 0
    if width not in RECEIPT_WIDTHS:
        errors["receipt_width"] = "Choose 80 mm or 58 mm."
    taken = db.scalar(select(Register.id).where(Register.code == code))
    if code and taken and taken != register_id:
        errors["code"] = f"{code} is already a till."
    if errors:
        raise ValidationFailed(field_errors=errors)
    assert branch is not None and warehouse is not None  # noqa: S101  (checked above)
    before = (
        {"code": row.code, "branch": str(row.branch_id), "warehouse": str(row.warehouse_id)}
        if row
        else None
    )
    if row is None:
        row = Register(code=code, name=name, branch_id=branch, warehouse_id=warehouse)
        db.add(row)
    row.code, row.name, row.branch_id, row.warehouse_id = code, name, branch, warehouse
    row.cost_centre_id, row.receipt_width, row.is_active = centre, width, data.is_active
    db.flush()
    common.audit(
        db,
        actor,
        "register.save",
        "pos_register",
        row.id,
        before=before,
        after={"code": code, "branch": str(branch), "warehouse": str(warehouse)},
        active=data.is_active,
    )
    return row.id


# ------------------------------------------------------------------ tenders


@dataclass(frozen=True, slots=True)
class TenderInput:
    name: str
    kind: str
    account_id: str
    allowed_offline: bool
    is_active: bool


@dataclass(frozen=True, slots=True)
class TenderRow:
    tender: Tender
    account: str | None  # None: the branch's cash-at-till account


def tenders(db: Session, *, active_only: bool = False) -> list[TenderRow]:
    codes = {a.id: f"{a.code} {a.name}" for a in finance.all_accounts(db)}
    query = select(Tender).order_by(Tender.is_active.desc(), Tender.position, Tender.name)
    if active_only:
        query = query.where(Tender.is_active)
    return [
        TenderRow(t, codes.get(t.account_id) if t.account_id else None) for t in db.scalars(query)
    ]


def save_tender(
    db: Session, actor: Actor, tender_id: uuid.UUID | None, data: TenderInput
) -> uuid.UUID:
    common.require(db, actor, common.SETTINGS)
    row = db.get(Tender, tender_id) if tender_id else None
    if tender_id and row is None:
        raise NotFound()
    errors: dict[str, str] = {}
    name = _name(data.name, "name", errors, 60)
    if data.kind not in TENDER_KINDS:
        errors["kind"] = "Choose what kind of payment this is."
    account = None
    if data.kind != "cash":
        assets = [a for a in accounts(db) if a.type == "asset"]
        account = _account(db, data.account_id, assets)
        if account is None:
            errors["account_id"] = "Choose the asset account this payment goes to."
    taken = db.scalar(select(Tender.id).where(func.lower(Tender.name) == name.lower()))
    if name and taken and taken != tender_id:
        errors["name"] = f"There's already a tender called {name}."
    if errors:
        raise ValidationFailed(field_errors=errors)
    if row is None:
        position = db.scalar(select(func.coalesce(func.max(Tender.position), -1))) or 0
        row = Tender(name=name, kind=data.kind, position=position + 1)
        db.add(row)
    before = {"kind": row.kind, "account": str(row.account_id) if row.account_id else None}
    row.name, row.kind = name, data.kind
    row.account_id = account.id if account else None
    row.allowed_offline, row.is_active = data.allowed_offline, data.is_active
    db.flush()
    common.audit(
        db,
        actor,
        "tender.save",
        "pos_tender",
        row.id,
        before=before,
        after={"kind": row.kind, "account": account.code if account else "branch cash"},
        active=data.is_active,
        offline=data.allowed_offline,
    )
    return row.id


# ------------------------------------------------------------------ discount presets


@dataclass(frozen=True, slots=True)
class DiscountInput:
    name: str
    basis: str
    value: str
    scope: str
    is_active: bool


def discounts(db: Session) -> list[DiscountPreset]:
    return list(
        db.scalars(
            select(DiscountPreset).order_by(DiscountPreset.is_active.desc(), DiscountPreset.name)
        )
    )


def save_discount(
    db: Session, actor: Actor, discount_id: uuid.UUID | None, data: DiscountInput
) -> uuid.UUID:
    common.require(db, actor, common.CATALOGUE)
    row = db.get(DiscountPreset, discount_id) if discount_id else None
    if discount_id and row is None:
        raise NotFound()
    errors: dict[str, str] = {}
    name = _name(data.name, "name", errors, 60)
    if data.basis not in DISCOUNT_BASES:
        errors["basis"] = "Choose a percentage or an amount."
    if data.scope not in DISCOUNT_SCOPES:
        errors["scope"] = "Choose one line or the whole sale."
    value = (
        common.parse_percent(data.value, "value", errors)
        if data.basis == "percent"
        else common.parse_money(data.value, "value", errors)
    )
    if value is not None and value <= 0:
        errors["value"] = "Enter more than 0."
    taken = db.scalar(
        select(DiscountPreset.id).where(func.lower(DiscountPreset.name) == name.lower())
    )
    if name and taken and taken != discount_id:
        errors["name"] = f"There's already a discount called {name}."
    if errors:
        raise ValidationFailed(field_errors=errors)
    assert value is not None  # noqa: S101  (checked above)
    if row is None:
        row = DiscountPreset(name=name, basis=data.basis, value=value, scope=data.scope)
        db.add(row)
    row.name, row.basis, row.value, row.scope = name, data.basis, value, data.scope
    row.is_active = data.is_active
    db.flush()
    common.audit(
        db,
        actor,
        "discount.save",
        "pos_discount",
        row.id,
        basis=data.basis,
        value=str(value),
        scope=data.scope,
        active=data.is_active,
    )
    return row.id


# ------------------------------------------------------------------ accounts and PIN lock


@dataclass(frozen=True, slots=True)
class SettingsInput:
    service_charge_account_id: str
    consumption_tax_account_id: str
    delivery_fee_account_id: str
    over_short_account_id: str
    receipt_footer: str
    pin_max_tries: str
    pin_lock_minutes: str
    offline_limit_hours: str = "24"


def _whole(value: str, key: str, low: int, high: int, errors: dict[str, str]) -> int:
    text = value.strip()
    if not text.isdigit() or not low <= int(text) <= high:
        errors[key] = f"Enter a whole number from {low} to {high}."
        return low
    return int(text)


def save_settings(db: Session, actor: Actor, data: SettingsInput) -> None:
    common.require(db, actor, common.SETTINGS)
    row = common.settings(db)
    everything = accounts(db)
    errors: dict[str, str] = {}
    picked: dict[str, finance.Account] = {}
    wanted = {
        "service_charge_account_id": ("income", "Choose an income account."),
        "consumption_tax_account_id": ("liability", "Choose a liability account."),
        "delivery_fee_account_id": ("income", "Choose an income account."),
        "over_short_account_id": ("expense", "Choose an expense account."),
    }
    for key, (kind, message) in wanted.items():
        found = _account(db, getattr(data, key), [a for a in everything if a.type == kind])
        if found is None:
            errors[key] = message
        else:
            picked[key] = found
    tries = _whole(data.pin_max_tries, "pin_max_tries", 3, 10, errors)
    minutes = _whole(data.pin_lock_minutes, "pin_lock_minutes", 1, 1440, errors)
    hours = _whole(data.offline_limit_hours, "offline_limit_hours", 1, 72, errors)
    footer = data.receipt_footer.strip()
    if len(footer) > 300:
        errors["receipt_footer"] = "Keep the footer to 300 characters."
    if errors:
        raise ValidationFailed(field_errors=errors)
    before = {
        key: str(getattr(row, key))
        for key in (*wanted, "pin_max_tries", "pin_lock_minutes", "offline_limit_hours")
    }
    for key, account in picked.items():
        setattr(row, key, account.id)
    row.receipt_footer = footer or None
    row.pin_max_tries, row.pin_lock_minutes = tries, minutes
    row.offline_limit_hours = hours
    db.flush()
    after = {key: str(getattr(row, key)) for key in before}
    common.audit(
        db,
        actor,
        "settings.save",
        "pos_settings",
        1,
        **{k: {"from": before[k], "to": after[k]} for k in before if before[k] != after[k]},
    )


@dataclass(frozen=True, slots=True)
class AccountLine:
    label: str
    account: str


def account_summary(db: Session) -> list[AccountLine]:
    """The accounts POS posts to, for the setup page's "Defaults to confirm"."""
    row = common.settings(db)
    names = {a.id: f"{a.code} {a.name}" for a in finance.all_accounts(db)}
    lines = [
        AccountLine(f"Tender: {t.tender.name}", t.account or "Each branch's cash-at-till account")
        for t in tenders(db, active_only=True)
    ]
    cash = _default_cash(db)
    return [
        AccountLine("Till cash (new branches)", f"{cash.code} {cash.name}" if cash else "—"),
        *lines,
        AccountLine("Service charge", names.get(row.service_charge_account_id, "")),
        AccountLine("Consumption tax", names.get(row.consumption_tax_account_id, "")),
        AccountLine("Delivery fees", names.get(row.delivery_fee_account_id, "")),
        AccountLine("Cash over and short", names.get(row.over_short_account_id, "")),
    ]


# ------------------------------------------------------------------ branches


@dataclass(frozen=True, slots=True)
class DayHours:
    weekday: int
    is_open: bool
    opens: time | None
    closes: time | None

    @property
    def label(self) -> str:
        return common.WEEKDAYS[self.weekday]


@dataclass(frozen=True, slots=True)
class BranchView:
    branch: Branch
    is_set_up: bool
    is_restaurant: bool
    cash_account_id: uuid.UUID | None
    cash_account: str | None
    service_charge_on: bool
    service_charge_pct: Decimal
    service_charge_types: list[str]
    consumption_tax_on: bool
    consumption_tax_pct: Decimal
    consumption_tax_types: list[str]
    hours: list[DayHours] = field(default_factory=list)
    closed: list[ClosedDate] = field(default_factory=list)
    tills: int = 0

    @property
    def hours_summary(self) -> str:
        open_days = [d for d in self.hours if d.is_open]
        if not open_days:
            return "No opening hours yet"
        return f"Open {len(open_days)} days a week"


def _default_cash(db: Session) -> finance.Account | None:
    return next((a for a in cash_accounts(db) if a.code == DEFAULT_CASH_ACCOUNT), None)


def branch_view(db: Session, branch_id: uuid.UUID) -> BranchView:
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise NotFound()
    row = db.get(BranchSettings, branch_id)
    defaults = BranchSettings(
        service_charge_pct=Decimal(10),
        service_charge_types=["dine_in"],
        consumption_tax_pct=Decimal(5),
        consumption_tax_types=list(common.CHARGE_ORDER_TYPES),
    )
    shown = row or defaults
    cash = db.get(finance.Account, row.cash_account_id) if row else _default_cash(db)
    stored = {
        h.weekday: h
        for h in db.scalars(select(OpeningHours).where(OpeningHours.branch_id == branch_id))
    }
    hours = [
        DayHours(
            day,
            day in stored,
            stored[day].opens if day in stored else None,
            stored[day].closes if day in stored else None,
        )
        for day in range(7)
    ]
    closed = list(
        db.scalars(
            select(ClosedDate).where(ClosedDate.branch_id == branch_id).order_by(ClosedDate.day)
        )
    )
    tills = db.scalar(
        select(func.count()).select_from(Register).where(Register.branch_id == branch_id)
    )
    return BranchView(
        branch=branch,
        is_set_up=row is not None,
        is_restaurant=bool(shown.is_restaurant),
        cash_account_id=cash.id if cash else None,
        cash_account=f"{cash.code} {cash.name}" if cash else None,
        service_charge_on=bool(shown.service_charge_on),
        service_charge_pct=shown.service_charge_pct,
        service_charge_types=list(shown.service_charge_types),
        consumption_tax_on=bool(shown.consumption_tax_on),
        consumption_tax_pct=shown.consumption_tax_pct,
        consumption_tax_types=list(shown.consumption_tax_types),
        hours=hours,
        closed=closed,
        tills=tills or 0,
    )


def branch_views(db: Session) -> list[BranchView]:
    return [branch_view(db, b.id) for b in branches(db)]


@dataclass(frozen=True, slots=True)
class BranchInput:
    is_restaurant: bool
    cash_account_id: str
    hours: list[tuple[bool, str, str]]  # Monday first: (open, opens HH:MM, closes HH:MM)
    service_charge_on: bool
    service_charge_pct: str
    service_charge_types: list[str]
    consumption_tax_on: bool
    consumption_tax_pct: str
    consumption_tax_types: list[str]


def _time(value: str, key: str, errors: dict[str, str]) -> time | None:
    try:
        return time.fromisoformat(value.strip())
    except ValueError:
        errors[key] = "Enter a time, like 10:00."
        return None


def _hours(data: BranchInput, errors: dict[str, str]) -> dict[int, tuple[time, time]]:
    if len(data.hours) != 7:
        raise ValidationFailed(field_errors={"form": "Enter the hours for each day."})
    hours: dict[int, tuple[time, time]] = {}
    for day, (is_open, opens, closes) in enumerate(data.hours):
        if not is_open:
            continue
        start = _time(opens, f"opens_{day}", errors)
        end = _time(closes, f"closes_{day}", errors)
        if start and end and start == end:
            errors[f"closes_{day}"] = "Closing can't be the same as opening."
        elif start and end:
            hours[day] = (start, end)
    return hours


def _charge_types(data: BranchInput, errors: dict[str, str]) -> None:
    for key, on, chosen, what in (
        (
            "service_charge_types",
            data.service_charge_on,
            data.service_charge_types,
            "the service charge",
        ),
        (
            "consumption_tax_types",
            data.consumption_tax_on,
            data.consumption_tax_types,
            "consumption tax",
        ),
    ):
        if not set(chosen) <= set(common.CHARGE_ORDER_TYPES):
            errors[key] = "Choose dine-in, takeaway or delivery."
        elif on and not chosen:
            errors[key] = f"Choose the orders {what} applies to."


def _ordered(chosen: list[str]) -> list[str]:
    return [t for t in common.CHARGE_ORDER_TYPES if t in chosen]


def save_branch(db: Session, actor: Actor, branch_id: uuid.UUID, data: BranchInput) -> None:
    common.require(db, actor, common.SETTINGS)
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise NotFound()
    if not branch.is_active:
        raise Conflict("This branch is inactive. Reactivate it in Organisation first.")
    errors: dict[str, str] = {}
    cash = _account(db, data.cash_account_id, cash_accounts(db))
    if cash is None:
        errors["cash_account_id"] = "Choose a cash or bank account for till cash."
    hours = _hours(data, errors)
    service = common.parse_percent(data.service_charge_pct, "service_charge_pct", errors)
    consumption = common.parse_percent(data.consumption_tax_pct, "consumption_tax_pct", errors)
    _charge_types(data, errors)
    if errors:
        raise ValidationFailed(field_errors=errors)
    assert cash is not None and service is not None and consumption is not None  # noqa: S101
    row = db.get(BranchSettings, branch_id)
    before = (
        {
            "restaurant": row.is_restaurant,
            "service_charge": f"{row.service_charge_pct}" if row.service_charge_on else "off",
            "consumption_tax": f"{row.consumption_tax_pct}" if row.consumption_tax_on else "off",
        }
        if row
        else None
    )
    if row is None:
        row = BranchSettings(branch_id=branch_id, cash_account_id=cash.id)
        db.add(row)
    row.is_restaurant, row.cash_account_id = data.is_restaurant, cash.id
    row.service_charge_on, row.service_charge_pct = data.service_charge_on, service
    row.service_charge_types = _ordered(data.service_charge_types)
    row.consumption_tax_on, row.consumption_tax_pct = data.consumption_tax_on, consumption
    row.consumption_tax_types = _ordered(data.consumption_tax_types)
    for old in db.scalars(select(OpeningHours).where(OpeningHours.branch_id == branch_id)):
        db.delete(old)
    db.flush()
    for day, (start, end) in hours.items():
        db.add(OpeningHours(branch_id=branch_id, weekday=day, opens=start, closes=end))
    db.flush()
    common.audit(
        db,
        actor,
        "branch.save",
        "branch",
        branch_id,
        before=before,
        after={
            "restaurant": data.is_restaurant,
            "service_charge": f"{service}" if data.service_charge_on else "off",
            "consumption_tax": f"{consumption}" if data.consumption_tax_on else "off",
            "open_days": len(hours),
        },
    )


def add_closed_date(
    db: Session, actor: Actor, branch_id: uuid.UUID, *, day: date | None, reason: str
) -> None:
    common.require(db, actor, common.SETTINGS)
    if db.get(Branch, branch_id) is None:
        raise NotFound()
    errors: dict[str, str] = {}
    if day is None:
        errors["closed_day"] = "Enter the date."
    text = " ".join(reason.split())
    if not text:
        errors["closed_reason"] = "Say why, like Christmas Day."
    elif len(text) > 120:
        errors["closed_reason"] = "Keep it to 120 characters."
    if day and db.scalar(
        select(ClosedDate.id).where(ClosedDate.branch_id == branch_id, ClosedDate.day == day)
    ):
        errors["closed_day"] = "That date is already closed."
    if errors:
        raise ValidationFailed(field_errors=errors)
    row = ClosedDate(branch_id=branch_id, day=day, reason=text)
    db.add(row)
    db.flush()
    common.audit(db, actor, "branch.close_date", "branch", branch_id, day=str(day), reason=text)


def remove_closed_date(
    db: Session, actor: Actor, branch_id: uuid.UUID, closed_id: uuid.UUID
) -> None:
    common.require(db, actor, common.SETTINGS)
    row = db.get(ClosedDate, closed_id)
    if row is None or row.branch_id != branch_id:
        raise NotFound()
    common.audit(db, actor, "branch.open_date", "branch", branch_id, day=str(row.day))
    db.delete(row)
    db.flush()
