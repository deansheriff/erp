"""The restaurant's menu setup (ADR 0037, stage 15d): kitchen stations, tables, modifier
groups and their modifiers, recipes, and the charges a branch adds on top of the goods."""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationFailed
from app.identity.schemas import Actor
from app.modules.finance import service as finance
from app.modules.pos import common
from app.modules.pos.models import (
    BranchSettings,
    DiningTable,
    Modifier,
    ModifierGroup,
    Product,
    ProductModifierGroup,
    RecipeLine,
    Station,
)
from app.org.models import Branch

QTY = Decimal("0.001")
ZERO = common.ZERO


def _name(value: str, key: str, limit: int, errors: dict[str, str]) -> str:
    text = " ".join(value.split())
    if not text:
        errors[key] = "Enter a name."
    elif len(text) > limit:
        errors[key] = f"Keep it to {limit} characters."
    return text


def parse_quantity(value: str, key: str, errors: dict[str, str]) -> Decimal | None:
    """More than 0, to three decimal places."""
    try:
        amount = Decimal(value.strip().replace(",", ""))
    except InvalidOperation:
        errors[key] = "Enter a quantity, like 0.25."
        return None
    if not amount.is_finite() or amount <= 0 or amount != amount.quantize(QTY):
        errors[key] = "Enter more than 0, to three decimal places at most."
        return None
    if amount > 100000:
        errors[key] = "That's too many."
        return None
    return amount


# ------------------------------------------------------------------ stations


@dataclass(frozen=True, slots=True)
class StationRow:
    station: Station
    products: int


def stations(db: Session, *, active_only: bool = False) -> list[StationRow]:
    counts = dict(
        db.execute(
            select(Product.station_id, func.count())
            .where(Product.is_active, Product.station_id.is_not(None))
            .group_by(Product.station_id)
        ).all()
    )
    query = select(Station).order_by(Station.is_active.desc(), Station.position, Station.name)
    if active_only:
        query = query.where(Station.is_active)
    return [StationRow(s, counts.get(s.id, 0)) for s in db.scalars(query)]


def save_station(
    db: Session, actor: Actor, station_id: uuid.UUID | None, *, name: str, is_active: bool
) -> uuid.UUID:
    common.require(db, actor, common.CATALOGUE)
    row = db.get(Station, station_id) if station_id else None
    if station_id and row is None:
        raise NotFound()
    errors: dict[str, str] = {}
    text = _name(name, "station_name", 40, errors)
    taken = db.scalar(select(Station.id).where(func.lower(Station.name) == text.lower()))
    if text and taken and taken != station_id:
        errors["station_name"] = f"There's already a station called {text}."
    if errors:
        raise ValidationFailed(field_errors=errors)
    before = row.name if row else None
    if row is None:
        position = db.scalar(select(func.coalesce(func.max(Station.position), -1))) or 0
        row = Station(name=text, position=position + 1)
        db.add(row)
    row.name, row.is_active = text, is_active
    db.flush()
    common.audit(
        db,
        actor,
        "station.save",
        "pos_station",
        row.id,
        name={"from": before, "to": text},
        active=is_active,
    )
    return row.id


# ------------------------------------------------------------------ tables


def tables(db: Session, branch_id: uuid.UUID, *, active_only: bool = False) -> list[DiningTable]:
    query = (
        select(DiningTable)
        .where(DiningTable.branch_id == branch_id)
        .order_by(
            DiningTable.is_active.desc(),
            DiningTable.area,
            DiningTable.position,
            DiningTable.name,
        )
    )
    if active_only:
        query = query.where(DiningTable.is_active)
    return list(db.scalars(query))


@dataclass(frozen=True, slots=True)
class TableInput:
    name: str
    area: str
    seats: str
    is_active: bool


def save_table(
    db: Session,
    actor: Actor,
    branch_id: uuid.UUID,
    table_id: uuid.UUID | None,
    data: TableInput,
) -> uuid.UUID:
    common.require(db, actor, common.CATALOGUE)
    if db.get(Branch, branch_id) is None:
        raise NotFound()
    row = db.get(DiningTable, table_id) if table_id else None
    if table_id and (row is None or row.branch_id != branch_id):
        raise NotFound()
    errors: dict[str, str] = {}
    name = _name(data.name, "table_name", 20, errors)
    area = " ".join(data.area.split()) or "Main hall"
    if len(area) > 40:
        errors["table_area"] = "Keep it to 40 characters."
    seats_text = data.seats.strip()
    if not seats_text.isdigit() or not 1 <= int(seats_text) <= 99:
        errors["table_seats"] = "Enter the seats, from 1 to 99."
    taken = db.scalar(
        select(DiningTable.id).where(
            DiningTable.branch_id == branch_id, func.lower(DiningTable.name) == name.lower()
        )
    )
    if name and taken and taken != table_id:
        errors["table_name"] = f"There's already a table {name} here."
    if errors:
        raise ValidationFailed(field_errors=errors)
    if row is None:
        position = (
            db.scalar(
                select(func.coalesce(func.max(DiningTable.position), -1)).where(
                    DiningTable.branch_id == branch_id
                )
            )
            or 0
        )
        row = DiningTable(branch_id=branch_id, name=name, position=position + 1)
        db.add(row)
    row.name, row.area, row.seats, row.is_active = name, area, int(seats_text), data.is_active
    db.flush()
    common.audit(
        db,
        actor,
        "table.save",
        "pos_table",
        row.id,
        branch=str(branch_id),
        name=name,
        area=area,
        seats=int(seats_text),
        active=data.is_active,
    )
    return row.id


# ------------------------------------------------------------------ modifiers


@dataclass(frozen=True, slots=True)
class GroupView:
    group: ModifierGroup
    modifiers: list[Modifier]
    products: int
    items: dict[uuid.UUID, str] = field(default_factory=dict)  # ingredient names

    @property
    def rule(self) -> str:
        low, high = self.group.min_choices, self.group.max_choices
        if low == high:
            return f"Choose {low}"
        if low == 0:
            return f"Up to {high}" if high > 1 else "Optional"
        return f"Choose {low} to {high}"


def groups(db: Session, *, active_only: bool = False) -> list[GroupView]:
    query = select(ModifierGroup).order_by(ModifierGroup.is_active.desc(), ModifierGroup.name)
    if active_only:
        query = query.where(ModifierGroup.is_active)
    rows = list(db.scalars(query))
    options: dict[uuid.UUID, list[Modifier]] = defaultdict(list)
    for m in db.scalars(
        select(Modifier)
        .where(Modifier.group_id.in_([g.id for g in rows]))
        .order_by(Modifier.position, Modifier.name)
    ):
        if m.is_active or not active_only:
            options[m.group_id].append(m)
    counts = dict(
        db.execute(
            select(ProductModifierGroup.group_id, func.count()).group_by(
                ProductModifierGroup.group_id
            )
        ).all()
    )
    link = finance.link()
    items = {
        m.item_id: (item.name if (item := link.item(db, m.item_id)) else "")
        for ms in options.values()
        for m in ms
        if m.item_id
    }
    return [GroupView(g, options[g.id], counts.get(g.id, 0), items) for g in rows]


@dataclass(frozen=True, slots=True)
class ModifierInput:
    id: str
    name: str
    price: str
    item_id: str
    item_quantity: str
    is_active: bool


@dataclass(frozen=True, slots=True)
class GroupInput:
    name: str
    min_choices: str
    max_choices: str
    is_active: bool
    modifiers: list[ModifierInput]


def _choices(data: GroupInput, errors: dict[str, str]) -> tuple[int, int]:
    low_text, high_text = data.min_choices.strip() or "0", data.max_choices.strip() or "1"
    if not low_text.isdigit() or int(low_text) > 20:
        errors["min_choices"] = "Enter 0 or more, as a whole number."
    if not high_text.isdigit() or not 1 <= int(high_text) <= 20:
        errors["max_choices"] = "Enter 1 to 20."
    if "min_choices" in errors or "max_choices" in errors:
        return 0, 1
    low, high = int(low_text), int(high_text)
    if low > high:
        errors["max_choices"] = "The most can't be fewer than the least."
    return low, high


@dataclass(frozen=True, slots=True)
class _Option:
    id: uuid.UUID | None
    name: str
    price: Decimal
    item_id: uuid.UUID | None
    item_quantity: Decimal | None
    is_active: bool


def _options(db: Session, data: GroupInput, errors: dict[str, str]) -> list[_Option]:
    link = finance.link()
    out: list[_Option] = []
    seen: set[str] = set()
    for i, m in enumerate(data.modifiers):
        if not (m.name.strip() or m.price.strip() or m.item_id.strip() or m.id):
            continue  # an empty row
        name = _name(m.name, f"modifier_{i}_name", 60, errors)
        if name.lower() in seen:
            errors[f"modifier_{i}_name"] = f"{name} is in the group twice."
        seen.add(name.lower())
        price = common.parse_money(m.price or "0", f"modifier_{i}_price", errors)
        item_id = common.uuid_or_none(m.item_id)
        quantity = None
        if m.item_id.strip():
            item = link.item(db, item_id) if item_id else None
            if item is None or not item.is_active:
                errors[f"modifier_{i}_item"] = "Choose an active inventory item."
            elif item.tracking == "serial":
                errors[f"modifier_{i}_item"] = "Items with serial numbers can't be ingredients."
            quantity = parse_quantity(m.item_quantity, f"modifier_{i}_quantity", errors)
        out.append(
            _Option(
                common.uuid_or_none(m.id),
                name,
                price or ZERO,
                item_id if m.item_id.strip() else None,
                quantity,
                m.is_active,
            )
        )
    if not any(o.is_active for o in out):
        errors["modifiers"] = "Add at least one active choice."
    return out


def save_group(
    db: Session, actor: Actor, group_id: uuid.UUID | None, data: GroupInput
) -> uuid.UUID:
    common.require(db, actor, common.CATALOGUE)
    row = db.get(ModifierGroup, group_id) if group_id else None
    if group_id and row is None:
        raise NotFound()
    errors: dict[str, str] = {}
    name = _name(data.name, "group_name", 60, errors)
    taken = db.scalar(
        select(ModifierGroup.id).where(func.lower(ModifierGroup.name) == name.lower())
    )
    if name and taken and taken != group_id:
        errors["group_name"] = f"There's already a group called {name}."
    low, high = _choices(data, errors)
    options = _options(db, data, errors)
    active = sum(1 for o in options if o.is_active)
    if not errors and low > active:
        errors["min_choices"] = f"There are only {active} choices to pick from."
    if errors:
        raise ValidationFailed(field_errors=errors)
    if row is None:
        row = ModifierGroup(name=name)
        db.add(row)
    row.name, row.min_choices, row.max_choices, row.is_active = name, low, high, data.is_active
    db.flush()
    current = {m.id: m for m in db.scalars(select(Modifier).where(Modifier.group_id == row.id))}
    kept: set[uuid.UUID] = set()
    for position, o in enumerate(options):
        mod = current.get(o.id) if o.id else None
        if mod is None:
            mod = Modifier(group_id=row.id, name=o.name)
            db.add(mod)
        mod.name, mod.price, mod.position, mod.is_active = o.name, o.price, position, o.is_active
        mod.item_id, mod.item_quantity = o.item_id, o.item_quantity
        db.flush()
        kept.add(mod.id)
    for mod_id, mod in current.items():
        if mod_id not in kept:  # dropped rows stay for past sales' records, switched off
            mod.is_active = False
    db.flush()
    common.audit(
        db,
        actor,
        "modifiers.save",
        "pos_modifier_group",
        row.id,
        name=name,
        choices=f"{low}-{high}",
        modifiers=[f"{o.name} {o.price}" for o in options if o.is_active],
    )
    return row.id


# ------------------------------------------------------------------ a product's menu side


@dataclass(frozen=True, slots=True)
class RecipeInput:
    item_id: str
    quantity: str


@dataclass(frozen=True, slots=True)
class MenuInput:
    station_id: str = ""
    recipe: list[RecipeInput] = field(default_factory=list)
    group_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class CheckedMenu:
    station_id: uuid.UUID | None
    recipe: list[tuple[uuid.UUID, Decimal]]
    group_ids: list[uuid.UUID]


def check_menu(db: Session, kind: str, data: MenuInput, errors: dict[str, str]) -> CheckedMenu:
    station = common.uuid_or_none(data.station_id)
    if data.station_id and station not in {s.station.id for s in stations(db, active_only=True)}:
        errors["station_id"] = "Choose an active station, or none."
    recipe: list[tuple[uuid.UUID, Decimal]] = []
    if kind == "recipe":
        link = finance.link()
        seen: set[uuid.UUID] = set()
        for i, line in enumerate(data.recipe):
            if not line.item_id.strip() and not line.quantity.strip():
                continue
            item_id = common.uuid_or_none(line.item_id)
            item = link.item(db, item_id) if item_id else None
            if item is None or not item.is_active:
                errors[f"recipe_{i}_item"] = "Choose an active inventory item."
                continue
            if item.tracking == "serial":
                errors[f"recipe_{i}_item"] = "Items with serial numbers can't be ingredients."
                continue
            if item.id in seen:
                errors[f"recipe_{i}_item"] = f"{item.name} is in the recipe twice."
                continue
            seen.add(item.id)
            quantity = parse_quantity(line.quantity, f"recipe_{i}_quantity", errors)
            if quantity is not None:
                recipe.append((item.id, quantity))
        if not recipe and not any(k.startswith("recipe_") for k in errors):
            errors["recipe"] = "Add the ingredients one portion uses."
    known = {g.group.id for g in groups(db, active_only=True)}
    wanted: list[uuid.UUID] = []
    for value in data.group_ids:
        group = common.uuid_or_none(value)
        if group is None or group not in known:
            errors["group_ids"] = "Choose active modifier groups."
        elif group not in wanted:
            wanted.append(group)
    return CheckedMenu(station, recipe, wanted)


def save_menu(db: Session, product: Product, menu: CheckedMenu) -> None:
    """Store a checked product's station, recipe and modifier groups."""
    product.station_id = menu.station_id
    for old in db.scalars(select(RecipeLine).where(RecipeLine.product_id == product.id)):
        db.delete(old)
    for old_group in db.scalars(
        select(ProductModifierGroup).where(ProductModifierGroup.product_id == product.id)
    ):
        db.delete(old_group)
    db.flush()
    for position, (item_id, quantity) in enumerate(menu.recipe):
        db.add(
            RecipeLine(product_id=product.id, item_id=item_id, quantity=quantity, position=position)
        )
    for position, group_id in enumerate(menu.group_ids):
        db.add(ProductModifierGroup(product_id=product.id, group_id=group_id, position=position))
    db.flush()


def recipe_of(db: Session, product_id: uuid.UUID) -> list[RecipeLine]:
    return list(
        db.scalars(
            select(RecipeLine)
            .where(RecipeLine.product_id == product_id)
            .order_by(RecipeLine.position)
        )
    )


def groups_of(db: Session, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[uuid.UUID]]:
    out: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for product_id, group_id in db.execute(
        select(ProductModifierGroup.product_id, ProductModifierGroup.group_id)
        .where(ProductModifierGroup.product_id.in_(product_ids))
        .order_by(ProductModifierGroup.position)
    ).all():
        out[product_id].append(group_id)
    return out


# ------------------------------------------------------------------ choosing modifiers


@dataclass(frozen=True, slots=True)
class Chosen:
    """The checked modifiers on a line, as sale lines keep them."""

    modifiers: list[Modifier]

    @property
    def price(self) -> Decimal:
        return sum((m.price for m in self.modifiers), ZERO)

    def record(self) -> list[dict[str, str]]:
        return [{"id": str(m.id), "name": m.name, "price": str(m.price)} for m in self.modifiers]

    @property
    def label(self) -> str:
        return ", ".join(m.name for m in self.modifiers)


def choose(
    db: Session,
    product: Product,
    modifier_ids: list[str],
    *,
    key: str = "modifiers",
    ordered_before: bool = False,
) -> Chosen:
    """Check a line's modifiers against the product's groups and their minimums and
    maximums. A tab's line being paid (`ordered_before`) keeps the options it was
    ordered with, even if one has since been switched off."""
    wanted = [common.uuid_or_none(v) for v in modifier_ids if v]
    if any(w is None for w in wanted) or len(set(wanted)) != len(wanted):
        raise ValidationFailed(field_errors={key: "Choose the options again."})
    if ordered_before:
        kept = list(db.scalars(select(Modifier).where(Modifier.id.in_(wanted))))
        groups = groups_of(db, [product.id]).get(product.id, [])
        place = {g: i for i, g in enumerate(groups)}
        return Chosen(sorted(kept, key=lambda m: (place.get(m.group_id, 99), m.position, m.name)))
    allowed = groups_of(db, [product.id]).get(product.id, [])
    group_rows = {
        g.id: g
        for g in db.scalars(
            select(ModifierGroup).where(ModifierGroup.id.in_(allowed), ModifierGroup.is_active)
        )
    }
    found = {
        m.id: m
        for m in db.scalars(
            select(Modifier).where(Modifier.id.in_([w for w in wanted if w]), Modifier.is_active)
        )
    }
    if len(found) != len(wanted) or any(m.group_id not in group_rows for m in found.values()):
        raise ValidationFailed(
            field_errors={key: f"Those options aren't offered on {product.name}."}
        )
    picked: dict[uuid.UUID, int] = defaultdict(int)
    for m in found.values():
        picked[m.group_id] += 1
    for group_id in allowed:
        group = group_rows.get(group_id)
        if group is None:
            continue
        count = picked.get(group_id, 0)
        if count < group.min_choices:
            raise ValidationFailed(
                field_errors={key: f"Choose {group.min_choices} from {group.name}."}
            )
        if count > group.max_choices:
            raise ValidationFailed(
                field_errors={key: f"Choose up to {group.max_choices} from {group.name}."}
            )
    order = {g: i for i, g in enumerate(allowed)}
    ordered = sorted(found.values(), key=lambda m: (order.get(m.group_id, 99), m.position, m.name))
    return Chosen(ordered)


def clean_note(value: str) -> str | None:
    return " ".join(value.split())[:200] or None


# ------------------------------------------------------------------ charges


@dataclass(frozen=True, slots=True)
class Charges:
    service_charge: Decimal = ZERO
    service_charge_vat: Decimal = ZERO  # inside the service charge
    consumption_tax: Decimal = ZERO
    service_charge_pct: Decimal = ZERO
    consumption_tax_pct: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return self.service_charge + self.consumption_tax


def _pct(of: Decimal, pct: Decimal) -> Decimal:
    return (of * pct / common.HUNDRED).quantize(common.CENT, rounding=ROUND_HALF_UP)


def charges(
    db: Session, branch_id: uuid.UUID, order_type: str, goods: Decimal, on: date
) -> Charges:
    """The service charge and consumption tax a branch adds for an order type, each on the
    goods after discounts, VAT included and without the other charge (ADR 0037). The
    service charge is standard-rated with VAT inside it (confirm)."""
    row = db.get(BranchSettings, branch_id)
    if row is None or goods <= 0:
        return Charges()
    service = consumption = ZERO
    service_pct = consumption_pct = ZERO
    if row.service_charge_on and order_type in row.service_charge_types:
        service_pct = row.service_charge_pct
        service = _pct(goods, service_pct)
    if row.consumption_tax_on and order_type in row.consumption_tax_types:
        consumption_pct = row.consumption_tax_pct
        consumption = _pct(goods, consumption_pct)
    vat = ZERO
    if service:
        rate = finance.vat_rate_on(db, on)
        if rate is None:
            raise Conflict("No VAT rate is set for today. Ask Finance to add one.")
        vat = common.vat_in(service, rate)
    return Charges(service, vat, consumption, service_pct, consumption_pct)


def charge_settings(db: Session, branch_id: uuid.UUID) -> dict[str, object]:
    """What the till needs to show the charges before the server works them out."""
    row = db.get(BranchSettings, branch_id)
    if row is None:
        return {"restaurant": False, "service": None, "consumption": None}
    return {
        "restaurant": bool(row.is_restaurant),
        "service": (
            {"pct": str(row.service_charge_pct), "types": list(row.service_charge_types)}
            if row.service_charge_on
            else None
        ),
        "consumption": (
            {"pct": str(row.consumption_tax_pct), "types": list(row.consumption_tax_types)}
            if row.consumption_tax_on
            else None
        ),
    }


def is_restaurant(db: Session, branch_id: uuid.UUID) -> bool:
    row = db.get(BranchSettings, branch_id)
    return bool(row and row.is_restaurant)
