"""The POS catalogue (ADR 0037): sections, products with barcodes, and each branch's price
and availability. Prices include VAT. A product is a stock item, a service, or (15d) a
recipe of ingredients; any can have a kitchen station and modifier groups."""

import re
import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core import numbering
from app.core.errors import NotFound, ValidationFailed
from app.identity.schemas import Actor
from app.modules.finance import service as finance
from app.modules.pos import common, restaurant, setup
from app.modules.pos.models import (
    VAT_CODES,
    Barcode,
    BranchPrice,
    Product,
    Register,
    Section,
)

SEQUENCE = "pos_product"
KINDS_NOW = ("stock", "recipe", "service")
BARCODE = re.compile(r"^[0-9A-Za-z\-.]{4,64}$")
AVAILABILITY_LABELS = {
    "available": "Available",
    "unavailable": "Unavailable",
    "out_of_stock": "Out of stock",
}
AVAILABILITY_TONES = {"available": "success", "unavailable": "neutral", "out_of_stock": "warning"}


# ------------------------------------------------------------------ sections


@dataclass(frozen=True, slots=True)
class SectionRow:
    section: Section
    products: int


def sections(db: Session, *, active_only: bool = False) -> list[SectionRow]:
    counts = dict(
        db.execute(
            select(Product.section_id, func.count())
            .where(Product.is_active)
            .group_by(Product.section_id)
        ).all()
    )
    query = select(Section).order_by(Section.is_active.desc(), Section.position, Section.name)
    if active_only:
        query = query.where(Section.is_active)
    return [SectionRow(s, counts.get(s.id, 0)) for s in db.scalars(query)]


def save_section(
    db: Session, actor: Actor, section_id: uuid.UUID | None, *, name: str, is_active: bool
) -> uuid.UUID:
    common.require(db, actor, common.CATALOGUE)
    row = db.get(Section, section_id) if section_id else None
    if section_id and row is None:
        raise NotFound()
    text = " ".join(name.split())
    errors: dict[str, str] = {}
    if not text:
        errors["section_name"] = "Enter a name."
    elif len(text) > 60:
        errors["section_name"] = "Keep it to 60 characters."
    taken = db.scalar(select(Section.id).where(func.lower(Section.name) == text.lower()))
    if text and taken and taken != section_id:
        errors["section_name"] = f"There's already a section called {text}."
    if errors:
        raise ValidationFailed(field_errors=errors)
    if row is None:
        position = db.scalar(select(func.coalesce(func.max(Section.position), -1))) or 0
        row = Section(name=text, position=position + 1)
        db.add(row)
    before = row.name if section_id else None
    row.name, row.is_active = text, is_active
    db.flush()
    common.audit(
        db,
        actor,
        "section.save",
        "pos_section",
        row.id,
        name={"from": before, "to": text},
        active=is_active,
    )
    return row.id


def product_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Product).where(Product.is_active)) or 0


# ------------------------------------------------------------------ products


def income_accounts(db: Session) -> list[finance.Account]:
    return [a for a in finance.postable(db) if a.type == "income"]


def stock_items(db: Session) -> list[finance.StockItem]:
    return finance.link().items(db)


def on_hand_label(db: Session, item_id: uuid.UUID) -> str:
    """What every warehouse holds of an item, for the product form's hint."""
    return f"{finance.link().on_hand(db, item_id).normalize():f}"


@dataclass(frozen=True, slots=True)
class BranchPriceInput:
    branch_id: str
    price: str
    is_available: bool


@dataclass(frozen=True, slots=True)
class ProductInput:
    kind: str
    item_id: str
    name: str
    code: str
    section_id: str
    price: str
    vat_code: str
    income_account_id: str
    barcodes: list[str]
    branches: list[BranchPriceInput]
    is_active: bool
    menu: restaurant.MenuInput = field(default_factory=restaurant.MenuInput)


def _barcodes(
    db: Session, values: list[str], product_id: uuid.UUID | None, errors: dict[str, str]
) -> list[str]:
    out: list[str] = []
    for raw in values:
        code = raw.strip()
        if not code or code in out:
            continue
        if not BARCODE.match(code):
            errors["barcodes"] = f"{code} isn't a barcode: use 4 to 64 letters and numbers."
            continue
        owner = db.scalar(select(Barcode.product_id).where(Barcode.code == code))
        if owner and owner != product_id:
            other = db.get(Product, owner)
            errors["barcodes"] = f"{code} is already on {other.name if other else 'a product'}."
            continue
        out.append(code)
    return out


@dataclass(frozen=True, slots=True)
class _Checked:
    item: finance.StockItem | None
    name: str
    code: str
    section: uuid.UUID | None
    price: Decimal
    account: finance.Account
    barcodes: list[str]
    overrides: dict[uuid.UUID, tuple[Decimal | None, bool]]
    menu: restaurant.CheckedMenu


def _item(db: Session, data: ProductInput, errors: dict[str, str]) -> finance.StockItem | None:
    if data.kind not in KINDS_NOW:
        errors["kind"] = "Choose a stock item, a recipe or a service."
    if data.kind != "stock":
        return None
    wanted = common.uuid_or_none(data.item_id)
    item = finance.link().item(db, wanted) if wanted else None
    if item is None or not item.is_active:
        errors["item_id"] = "Choose the active inventory item it sells."
    elif item.tracking == "serial":
        errors["item_id"] = "Items with serial numbers can't be sold at the till yet."
    return item


def _product_code(
    db: Session, value: str, product_id: uuid.UUID | None, errors: dict[str, str]
) -> str:
    code = value.strip().upper()
    if code and (len(code) > 30 or not re.fullmatch(r"[A-Z0-9\-]+", code)):
        errors["code"] = "Use up to 30 letters, numbers and dashes, or leave it blank."
    elif code:
        taken = db.scalar(select(Product.id).where(Product.code == code))
        if taken and taken != product_id:
            errors["code"] = f"{code} is already a product."
    return code


def _overrides(
    db: Session, entries: list[BranchPriceInput], errors: dict[str, str]
) -> dict[uuid.UUID, tuple[Decimal | None, bool]]:
    known = {b.id for b in setup.branches(db, active_only=False)}
    out: dict[uuid.UUID, tuple[Decimal | None, bool]] = {}
    for entry in entries:
        branch = common.uuid_or_none(entry.branch_id)
        if branch is None or branch not in known:
            continue
        own = common.parse_money(entry.price, f"branch_price_{branch}", errors, blank=True)
        out[branch] = (own, entry.is_available)
    return out


def _check(db: Session, product_id: uuid.UUID | None, data: ProductInput) -> _Checked:
    errors: dict[str, str] = {}
    item = _item(db, data, errors)
    name = " ".join(data.name.split()) or (item.name if item else "")
    if not name:
        errors["name"] = "Enter a name."
    elif len(name) > 120:
        errors["name"] = "Keep it to 120 characters."
    code = _product_code(db, data.code, product_id, errors)
    section = common.uuid_or_none(data.section_id)
    if data.section_id and section not in {s.section.id for s in sections(db, active_only=True)}:
        errors["section_id"] = "Choose an active section, or leave it blank."
    price = common.parse_money(data.price, "price", errors)
    if data.vat_code not in VAT_CODES:
        errors["vat_code"] = "Choose standard, zero-rated or exempt."
    wanted = common.uuid_or_none(data.income_account_id)
    account = next((a for a in income_accounts(db) if a.id == wanted), None)
    if account is None:
        errors["income_account_id"] = "Choose an income account."
    barcodes = _barcodes(db, data.barcodes, product_id, errors)
    overrides = _overrides(db, data.branches, errors)
    menu = restaurant.check_menu(db, data.kind, data.menu, errors)
    if errors:
        raise ValidationFailed(field_errors=errors)
    assert price is not None and account is not None  # noqa: S101  (checked above)
    return _Checked(item, name, code, section, price, account, barcodes, overrides, menu)


def save_product(
    db: Session, actor: Actor, product_id: uuid.UUID | None, data: ProductInput
) -> uuid.UUID:
    common.require(db, actor, common.CATALOGUE)
    row = db.get(Product, product_id) if product_id else None
    if product_id and row is None:
        raise NotFound()
    ok = _check(db, product_id, data)
    before = (
        {"price": str(row.price), "vat": row.vat_code, "active": row.is_active} if row else None
    )
    if row is None:
        row = Product(
            code=ok.code or numbering.next_number(db, SEQUENCE),
            name=ok.name,
            kind=data.kind,
            income_account_id=ok.account.id,
            vat_code=data.vat_code,
            price=ok.price,
        )
        db.add(row)
    elif ok.code:
        row.code = ok.code
    row.name, row.kind = ok.name, data.kind
    row.item_id = ok.item.id if ok.item else None
    row.section_id = ok.section
    row.income_account_id, row.vat_code, row.price = ok.account.id, data.vat_code, ok.price
    row.is_active = data.is_active
    db.flush()
    _replace_barcodes(db, row.id, ok.barcodes)
    _replace_prices(db, row.id, ok.overrides)
    restaurant.save_menu(db, row, ok.menu)
    common.audit(
        db,
        actor,
        "product.save",
        "pos_product",
        row.id,
        before=before,
        after={"price": str(ok.price), "vat": data.vat_code, "active": data.is_active},
        barcodes=ok.barcodes,
        station=str(ok.menu.station_id) if ok.menu.station_id else None,
        recipe={str(i): str(q) for i, q in ok.menu.recipe},
        modifier_groups=[str(g) for g in ok.menu.group_ids],
        branches={
            str(b): (str(p) if p is not None else None, a) for b, (p, a) in ok.overrides.items()
        },
    )
    return row.id


def _replace_barcodes(db: Session, product_id: uuid.UUID, codes: list[str]) -> None:
    current = {
        b.code: b for b in db.scalars(select(Barcode).where(Barcode.product_id == product_id))
    }
    for code, row in current.items():
        if code not in codes:
            db.delete(row)
    db.flush()
    for code in codes:
        if code not in current:
            db.add(Barcode(code=code, product_id=product_id))
    db.flush()


def _replace_prices(
    db: Session, product_id: uuid.UUID, overrides: dict[uuid.UUID, tuple[Decimal | None, bool]]
) -> None:
    current = {
        p.branch_id: p
        for p in db.scalars(select(BranchPrice).where(BranchPrice.product_id == product_id))
    }
    for branch, (price, available) in overrides.items():
        row = current.get(branch)
        if price is None and available:  # the defaults: nothing to keep
            if row is not None:
                db.delete(row)
            continue
        if row is None:
            row = BranchPrice(product_id=product_id, branch_id=branch)
            db.add(row)
        row.price, row.is_available = price, available
    db.flush()


# ------------------------------------------------------------------ views


@dataclass(frozen=True, slots=True)
class BranchPriceView:
    branch_id: uuid.UUID
    branch: str
    price: Decimal | None
    is_available: bool


@dataclass(frozen=True, slots=True)
class ProductView:
    product: Product
    item: finance.StockItem | None
    barcodes: list[str]
    branches: list[BranchPriceView] = field(default_factory=list)
    recipe: list[tuple[uuid.UUID, Decimal]] = field(default_factory=list)
    group_ids: list[uuid.UUID] = field(default_factory=list)


def get_product(db: Session, actor: Actor, product_id: uuid.UUID) -> ProductView:
    common.require(db, actor, common.CATALOGUE)
    row = db.get(Product, product_id)
    if row is None:
        raise NotFound()
    own = {
        p.branch_id: p
        for p in db.scalars(select(BranchPrice).where(BranchPrice.product_id == product_id))
    }
    return ProductView(
        row,
        finance.link().item(db, row.item_id) if row.item_id else None,
        list(
            db.scalars(
                select(Barcode.code).where(Barcode.product_id == product_id).order_by(Barcode.code)
            )
        ),
        [
            BranchPriceView(
                b.id,
                b.name,
                own[b.id].price if b.id in own else None,
                own[b.id].is_available if b.id in own else True,
            )
            for b in setup.branches(db)
        ],
        [(r.item_id, r.quantity) for r in restaurant.recipe_of(db, row.id)],
        restaurant.groups_of(db, [row.id]).get(row.id, []),
    )


def branch_rows(db: Session) -> list[BranchPriceView]:
    """Every active branch at the defaults, for a new product's form."""
    return [BranchPriceView(b.id, b.name, None, True) for b in setup.branches(db)]


def _branch_warehouses(db: Session, branch_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(Register.warehouse_id)
            .where(Register.branch_id == branch_id, Register.is_active)
            .distinct()
        )
    )


def availability(
    db: Session, product: Product, branch_id: uuid.UUID, own: BranchPrice | None
) -> str:
    """Unavailable when the branch marked it so; out of stock when a stock product has
    nothing at the branch's tills' warehouses; else available (ADR 0037)."""
    if own is not None and not own.is_available:
        return "unavailable"
    if product.kind == "stock" and product.item_id:
        link = finance.link()
        held = sum(
            (link.on_hand(db, product.item_id, w) for w in _branch_warehouses(db, branch_id)),
            common.ZERO,
        )
        if held <= 0:
            return "out_of_stock"
    return "available"


@dataclass(frozen=True, slots=True)
class ProductRow:
    product: Product
    section: str | None
    barcode: str | None
    vat_label: str
    branch_price: Decimal | None
    availability: str | None  # at the chosen branch


@dataclass(frozen=True, slots=True)
class Filters:
    q: str = ""
    section_id: uuid.UUID | None = None
    kind: str = ""
    branch_id: uuid.UUID | None = None
    availability: str = ""
    show_inactive: bool = False


def vat_label(db: Session, vat_code: str, on: date) -> str:
    if vat_code != "standard":
        return common.VAT_LABELS[vat_code]
    rate = finance.vat_rate_on(db, on)
    return f"Standard {rate.normalize():f}%" if rate is not None else "Standard (no rate set)"


def products(db: Session, actor: Actor, filters: Filters, *, today: date) -> list[ProductRow]:
    common.require(db, actor, common.CATALOGUE)
    query = select(Product).order_by(Product.name)
    if not filters.show_inactive:
        query = query.where(Product.is_active)
    if filters.section_id:
        query = query.where(Product.section_id == filters.section_id)
    if filters.kind in common.KIND_LABELS:
        query = query.where(Product.kind == filters.kind)
    if filters.q.strip():
        like = f"%{filters.q.strip()}%"
        query = query.where(
            or_(
                Product.name.ilike(like),
                Product.code.ilike(like),
                Product.id.in_(select(Barcode.product_id).where(Barcode.code.ilike(like))),
            )
        )
    found = list(db.scalars(query.limit(500)))
    ids = [p.id for p in found]
    names = {s.section.id: s.section.name for s in sections(db)}
    first_barcode: dict[uuid.UUID, str] = {}
    for product_id, code in db.execute(
        select(Barcode.product_id, Barcode.code)
        .where(Barcode.product_id.in_(ids))
        .order_by(Barcode.code)
    ).all():
        first_barcode.setdefault(product_id, code)
    own: dict[uuid.UUID, BranchPrice] = {}
    if filters.branch_id:
        own = {
            p.product_id: p
            for p in db.scalars(
                select(BranchPrice).where(
                    BranchPrice.branch_id == filters.branch_id, BranchPrice.product_id.in_(ids)
                )
            )
        }
    labels = {code: vat_label(db, code, today) for code in VAT_CODES}
    rows = []
    for p in found:
        mine = own.get(p.id)
        state = availability(db, p, filters.branch_id, mine) if filters.branch_id else None
        if filters.availability and state != filters.availability:
            continue
        rows.append(
            ProductRow(
                p,
                names.get(p.section_id) if p.section_id else None,
                first_barcode.get(p.id),
                labels[p.vat_code],
                mine.price if mine else None,
                state,
            )
        )
    return rows


def vat_preview(db: Session, price: Decimal, vat_code: str, on: date) -> tuple[Decimal, Decimal]:
    """(VAT, net) inside a VAT-inclusive price on a date."""
    rate = finance.vat_rate_on(db, on) if vat_code == "standard" else None
    vat = common.vat_in(price, rate) if rate else common.ZERO
    return vat, price - vat
