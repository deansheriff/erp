"""POS reports (ADR 0037, stage 15g): today's figures, sales grouped by day, branch,
till, cashier, product, section, tender or order type, VAT and the charges, and shift
history with cash differences, each as a CSV too. Readers with `pos.report.read` see
their branch if they supervise tills, and every branch otherwise (as on Sales).

Sales are counted on the day they were sold (the business's time zone); refunds of
those sales come off them. Charges (service charge, consumption tax, delivery fees) are
on the Tax report, not in goods."""

import csv
import io
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Date, Interval, cast, func, literal, select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.config import get_settings
from app.identity.schemas import Actor
from app.modules.pos import common, selling
from app.modules.pos.models import (
    BotOrder,
    OfflineSale,
    Payment,
    Product,
    Refund,
    RefundLine,
    RefundPayment,
    Register,
    Sale,
    SaleLine,
    Section,
    Shift,
    Shortfall,
    Tender,
)
from app.org.models import Branch

REPORTS = "pos.report.read"
ZERO = common.ZERO
GROUPS = {
    "day": "Day",
    "branch": "Branch",
    "till": "Till",
    "cashier": "Cashier",
    "product": "Product",
    "section": "Section",
    "tender": "Tender",
    "order_type": "Order type",
}
TABS = ("sales", "tax", "shifts")


def _tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def _local(column: Any) -> Any:
    """A timestamp in the business's local time. Shifted by the zone's offset now rather
    than by its name, so it works on databases without the time zone files (the
    business's zone, Africa/Lagos, has no summer time)."""
    offset = clock.now().astimezone(_tz()).utcoffset() or timedelta(0)
    return func.timezone(literal(offset, type_=Interval), column)


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    tz = _tz()
    return datetime.combine(start, time.min, tz), datetime.combine(
        end + timedelta(days=1), time.min, tz
    )


def scope(db: Session, actor: Actor) -> uuid.UUID | None:
    """The branch a reader is limited to, or None for every branch."""
    common.require(db, actor, REPORTS)
    if selling.any_branch(db, actor) or selling.wide_reader(db, actor):
        return None
    home = selling.home_branch(db, actor)
    return home or uuid.UUID(int=0)  # no branch on HR: sees nothing


@dataclass(frozen=True, slots=True)
class Filters:
    start: date
    end: date
    branch_id: uuid.UUID | None = None
    register_id: uuid.UUID | None = None
    group: str = "day"


def _limit(db: Session, actor: Actor, filters: Filters) -> Filters:
    """The reader's own branch overrides any other they ask for."""
    own = scope(db, actor)
    if own is not None:
        return Filters(filters.start, filters.end, own, filters.register_id, filters.group)
    return filters


def _sales(filters: Filters) -> Any:
    low, high = _bounds(filters.start, filters.end)
    query = select(Sale.id).where(Sale.sold_at >= low, Sale.sold_at < high)
    if filters.branch_id:
        query = query.where(Sale.branch_id == filters.branch_id)
    if filters.register_id:
        query = query.where(Sale.register_id == filters.register_id)
    return query


# ------------------------------------------------------------------ sales


@dataclass
class Row:
    key: str
    label: str
    detail: str = ""
    sales: int = 0
    quantity: Decimal = ZERO
    gross: Decimal = ZERO  # VAT included, before discounts
    discounts: Decimal = ZERO
    refunds: Decimal = ZERO
    net: Decimal = ZERO  # VAT included, after discounts and refunds
    vat: Decimal = ZERO
    cost: Decimal | None = ZERO

    @property
    def margin(self) -> Decimal | None:
        """Of what was earned net of VAT, what's left after the cost of stock."""
        earned = self.net - self.vat
        if self.cost is None or earned <= 0:
            return None
        return ((earned - self.cost) / earned * 100).quantize(Decimal("0.1"))


@dataclass
class SalesReport:
    filters: Filters
    rows: list[Row] = field(default_factory=list)
    total: Row = field(default_factory=lambda: Row("total", "Total"))


def _names(  # noqa: PLR0911  (one lookup for each grouping)
    db: Session, group: str, keys: set[Any]
) -> dict[Any, tuple[str, str]]:
    """Label and detail for each group key."""
    clean = {k for k in keys if k is not None}
    if group == "branch":
        return {
            i: (n, "")
            for i, n in db.execute(select(Branch.id, Branch.name).where(Branch.id.in_(clean)))
        }
    if group == "till":
        return {
            i: (c, n)
            for i, c, n in db.execute(
                select(Register.id, Register.code, Register.name).where(Register.id.in_(clean))
            )
        }
    if group == "cashier":
        return {k: (v, "") for k, v in selling.names(db, set(clean)).items()}
    if group == "product":
        sections = dict(db.execute(select(Section.id, Section.name)).all())
        return {
            p.id: (p.name, sections.get(p.section_id, "") if p.section_id else "")
            for p in db.scalars(select(Product).where(Product.id.in_(clean)))
        }
    if group == "section":
        return {
            i: (n, "")
            for i, n in db.execute(select(Section.id, Section.name).where(Section.id.in_(clean)))
        }
    if group == "order_type":
        return {k: (common.ORDER_TYPE_LABELS.get(k, k), "") for k in clean}
    return {k: (f"{k:%a %d %b %Y}" if isinstance(k, date) else str(k), "") for k in clean}


def _key_column(group: str) -> Any:
    return {
        "day": cast(_local(Sale.sold_at), Date),
        "branch": Sale.branch_id,
        "till": Sale.register_id,
        "cashier": Sale.cashier_id,
        "product": SaleLine.product_id,
        "section": Product.section_id,
        "order_type": Sale.order_type,
    }[group]


def sales_report(db: Session, actor: Actor, filters: Filters) -> SalesReport:
    filters = _limit(db, actor, filters)
    if filters.group == "tender":
        return _tender_report(db, filters)
    group = filters.group if filters.group in GROUPS else "day"
    key = _key_column(group)
    back = (
        select(
            RefundLine.sale_line_id.label("line_id"),
            func.sum(RefundLine.quantity).label("q"),
            func.sum(RefundLine.amount).label("a"),
            func.sum(RefundLine.vat).label("v"),
            func.sum(RefundLine.cost).label("c"),
        )
        .group_by(RefundLine.sale_line_id)
        .subquery()
    )
    rows = db.execute(
        select(
            key.label("key"),
            func.count(func.distinct(Sale.id)),
            func.coalesce(func.sum(SaleLine.quantity), 0),
            func.coalesce(func.sum(SaleLine.amount + SaleLine.discount), 0),
            func.coalesce(func.sum(SaleLine.discount), 0),
            func.coalesce(func.sum(SaleLine.amount), 0),
            func.coalesce(func.sum(SaleLine.vat), 0),
            func.coalesce(func.sum(SaleLine.cost), 0),
            func.coalesce(func.sum(back.c.q), 0),
            func.coalesce(func.sum(back.c.a), 0),
            func.coalesce(func.sum(back.c.v), 0),
            func.coalesce(func.sum(back.c.c), 0),
        )
        .select_from(SaleLine)
        .join(Sale, Sale.id == SaleLine.sale_id)
        .join(Product, Product.id == SaleLine.product_id)
        .outerjoin(back, back.c.line_id == SaleLine.id)
        .where(Sale.id.in_(_sales(filters)))
        .group_by(key)
    ).all()
    labels = _names(db, group, {r[0] for r in rows})
    report = SalesReport(
        Filters(filters.start, filters.end, filters.branch_id, filters.register_id, group)
    )
    for k, sales, qty, gross, disc, amount, vat, cost, rq, ra, rv, rc in rows:
        label, detail = labels.get(k, ("No section" if group == "section" else "—", ""))
        row = Row(
            str(k),
            label,
            detail,
            int(sales),
            Decimal(qty) - Decimal(rq),
            Decimal(gross),
            Decimal(disc),
            Decimal(ra),
            Decimal(amount) - Decimal(ra),
            Decimal(vat) - Decimal(rv),
            Decimal(cost) - Decimal(rc),
        )
        report.rows.append(row)
    report.rows.sort(key=lambda r: r.key if group == "day" else -r.net, reverse=group == "day")
    total = report.total
    total.sales = db.scalar(select(func.count()).select_from(_sales(filters).subquery())) or 0
    for r in report.rows:
        total.quantity += r.quantity
        total.gross += r.gross
        total.discounts += r.discounts
        total.refunds += r.refunds
        total.net += r.net
        total.vat += r.vat
        total.cost = (total.cost or ZERO) + (r.cost or ZERO)
    return report


def _tender_report(db: Session, filters: Filters) -> SalesReport:
    """Takings by tender: what each took (cash less change), less what went back by it."""
    sales = _sales(filters)
    taken = db.execute(
        select(
            Payment.tender_id, func.count(func.distinct(Payment.sale_id)), func.sum(Payment.amount)
        )
        .where(Payment.sale_id.in_(sales))
        .group_by(Payment.tender_id)
    ).all()
    change = Decimal(
        db.scalar(select(func.coalesce(func.sum(Sale.change_given), 0)).where(Sale.id.in_(sales)))
        or 0
    )
    back = dict(
        db.execute(
            select(RefundPayment.tender_id, func.sum(RefundPayment.amount))
            .join(Refund, Refund.id == RefundPayment.refund_id)
            .where(Refund.sale_id.in_(sales))
            .group_by(RefundPayment.tender_id)
        ).all()
    )
    tenders = {t.id: t for t in db.scalars(select(Tender))}
    report = SalesReport(
        Filters(filters.start, filters.end, filters.branch_id, filters.register_id, "tender")
    )
    for tender_id, count, amount in taken:
        t = tenders.get(tender_id)
        gross = Decimal(amount) - (change if t is not None and t.kind == "cash" else ZERO)
        refunded = Decimal(back.get(tender_id, 0) or 0)
        report.rows.append(
            Row(
                str(tender_id),
                t.name if t else "—",
                common.TENDER_LABELS.get(t.kind, "") if t else "",
                int(count),
                ZERO,
                gross,
                ZERO,
                refunded,
                gross - refunded,
                ZERO,
                None,
            )
        )
    report.rows.sort(key=lambda r: -r.net)
    total = report.total
    total.sales = db.scalar(select(func.count()).select_from(sales.subquery())) or 0
    total.cost = None
    for r in report.rows:
        total.gross += r.gross
        total.refunds += r.refunds
        total.net += r.net
    return report


# ------------------------------------------------------------------ tax


@dataclass
class TaxRow:
    branch: str
    goods: Decimal = ZERO
    goods_vat: Decimal = ZERO
    service_charge: Decimal = ZERO
    service_vat: Decimal = ZERO
    consumption_tax: Decimal = ZERO
    delivery_fees: Decimal = ZERO
    delivery_vat: Decimal = ZERO
    refunded_vat: Decimal = ZERO
    refunded_consumption: Decimal = ZERO

    @property
    def vat_output(self) -> Decimal:
        return self.goods_vat + self.service_vat + self.delivery_vat - self.refunded_vat

    @property
    def consumption_payable(self) -> Decimal:
        return self.consumption_tax - self.refunded_consumption

    def add(self, other: "TaxRow") -> None:
        for name in (
            "goods",
            "goods_vat",
            "service_charge",
            "service_vat",
            "consumption_tax",
            "delivery_fees",
            "delivery_vat",
            "refunded_vat",
            "refunded_consumption",
        ):
            setattr(self, name, getattr(self, name) + getattr(other, name))


@dataclass
class TaxReport:
    filters: Filters
    rows: list[TaxRow] = field(default_factory=list)
    total: TaxRow = field(default_factory=lambda: TaxRow("Total"))


def tax_report(db: Session, actor: Actor, filters: Filters) -> TaxReport:
    """VAT and the charges by branch: sales in the period, less refunds given in it."""
    filters = _limit(db, actor, filters)
    rows: dict[uuid.UUID, TaxRow] = {}
    names = dict(db.execute(select(Branch.id, Branch.name)).all())
    for branch_id, total, vat, sc, sc_vat, ct, fee, fee_vat in db.execute(
        select(
            Sale.branch_id,
            func.sum(Sale.total),
            func.sum(Sale.vat),
            func.sum(Sale.service_charge),
            func.sum(Sale.service_charge_vat),
            func.sum(Sale.consumption_tax),
            func.sum(Sale.delivery_fee),
            func.sum(Sale.delivery_fee_vat),
        )
        .where(Sale.id.in_(_sales(filters)))
        .group_by(Sale.branch_id)
    ).all():
        rows[branch_id] = TaxRow(
            names.get(branch_id, ""),
            Decimal(total) - Decimal(sc) - Decimal(ct) - Decimal(fee),
            Decimal(vat) - Decimal(sc_vat) - Decimal(fee_vat),
            Decimal(sc),
            Decimal(sc_vat),
            Decimal(ct),
            Decimal(fee),
            Decimal(fee_vat),
        )
    low, high = _bounds(filters.start, filters.end)
    refunds = select(
        Refund.branch_id, func.sum(Refund.vat), func.sum(Refund.consumption_tax)
    ).where(Refund.created_at >= low, Refund.created_at < high)
    if filters.branch_id:
        refunds = refunds.where(Refund.branch_id == filters.branch_id)
    if filters.register_id:
        refunds = refunds.where(Refund.register_id == filters.register_id)
    for branch_id, vat, ct in db.execute(refunds.group_by(Refund.branch_id)).all():
        row = rows.setdefault(branch_id, TaxRow(names.get(branch_id, "")))
        row.refunded_vat, row.refunded_consumption = Decimal(vat), Decimal(ct)
    report = TaxReport(filters, sorted(rows.values(), key=lambda r: r.branch))
    for r in report.rows:
        report.total.add(r)
    return report


# ------------------------------------------------------------------ shifts


@dataclass(frozen=True, slots=True)
class ShiftLine:
    shift: Shift
    till: str
    cashier: str
    sales: int
    takings: Decimal
    expected: Decimal | None
    decided_by: str | None

    @property
    def difference(self) -> Decimal | None:
        s = self.shift
        if s.counted_cash is None or self.expected is None or s.status in ("open", "recount"):
            return None
        return s.counted_cash - self.expected


@dataclass
class ShiftReport:
    filters: Filters
    rows: list[ShiftLine] = field(default_factory=list)

    @property
    def differing(self) -> list[ShiftLine]:
        return [r for r in self.rows if r.difference]

    @property
    def over(self) -> Decimal:
        return sum((r.difference for r in self.rows if r.difference and r.difference > 0), ZERO)

    @property
    def short(self) -> Decimal:
        return sum((-r.difference for r in self.rows if r.difference and r.difference < 0), ZERO)


def shift_report(db: Session, actor: Actor, filters: Filters) -> ShiftReport:
    filters = _limit(db, actor, filters)
    query = (
        select(Shift)
        .where(Shift.business_day >= filters.start, Shift.business_day <= filters.end)
        .order_by(Shift.business_day.desc(), Shift.opened_at.desc())
        .limit(1000)
    )
    if filters.branch_id:
        query = query.where(Shift.branch_id == filters.branch_id)
    if filters.register_id:
        query = query.where(Shift.register_id == filters.register_id)
    shifts = list(db.scalars(query))
    ids = [s.id for s in shifts]
    figures = {
        shift_id: (int(n), Decimal(t))
        for shift_id, n, t in db.execute(
            select(Sale.shift_id, func.count(), func.coalesce(func.sum(Sale.total), 0))
            .where(Sale.shift_id.in_(ids))
            .group_by(Sale.shift_id)
        ).all()
    }
    codes = dict(db.execute(select(Register.id, Register.code)).all())
    people: set[uuid.UUID | None] = {s.cashier_id for s in shifts}
    people.update(s.decided_by for s in shifts)
    who = selling.names(db, people)
    out = []
    for s in shifts:
        expected = (
            s.expected_cash if s.expected_cash is not None else selling.cash_figures(db, s)[2]
        )
        n, takings = figures.get(s.id, (0, ZERO))
        out.append(
            ShiftLine(
                s,
                codes.get(s.register_id, ""),
                who.get(s.cashier_id, ""),
                n,
                takings,
                expected,
                who.get(s.decided_by) if s.decided_by else None,
            )
        )
    return ShiftReport(filters, out)


# ------------------------------------------------------------------ today


@dataclass
class Today:
    day: date
    branch_id: uuid.UUID | None
    net: Decimal = ZERO
    net_last_week: Decimal = ZERO
    sales: int = 0
    refunds: Decimal = ZERO
    refund_count: int = 0
    discounts: Decimal = ZERO
    cash_difference: Decimal = ZERO
    hours: list[tuple[int, Decimal]] = field(default_factory=list)
    branches: list[dict[str, Any]] = field(default_factory=list)
    products: list[tuple[str, Decimal]] = field(default_factory=list)
    tenders: list[Row] = field(default_factory=list)
    attention: list[tuple[str, str, int]] = field(default_factory=list)  # text, link, count

    @property
    def average(self) -> Decimal:
        return (self.net / self.sales).quantize(common.CENT) if self.sales else ZERO

    @property
    def change(self) -> Decimal | None:
        if not self.net_last_week:
            return None
        return ((self.net - self.net_last_week) / self.net_last_week * 100).quantize(Decimal("0.1"))

    @property
    def peak(self) -> tuple[int, Decimal] | None:
        busy = [h for h in self.hours if h[1]]
        return max(busy, key=lambda h: h[1]) if busy else None


def today(db: Session, actor: Actor, branch_id: uuid.UUID | None) -> Today:
    """What the POS home shows: today's figures against the same day last week, sales by
    hour, the branches, top products, takings by tender and what needs attention."""
    day = clock.today()
    own = scope(db, actor)
    wanted = own or branch_id
    view = Today(day, wanted)
    by_product = sales_report(db, actor, Filters(day, day, wanted, None, "product"))
    view.net, view.sales = by_product.total.net, by_product.total.sales
    view.discounts = by_product.total.discounts
    view.products = [(r.label, r.quantity) for r in by_product.rows if r.quantity > 0][:5]
    view.products.sort(key=lambda p: -p[1])
    view.net_last_week = sales_report(
        db, actor, Filters(day - timedelta(days=7), day - timedelta(days=7), wanted, None, "day")
    ).total.net
    view.tenders = sales_report(db, actor, Filters(day, day, wanted, None, "tender")).rows
    sales = _sales(Filters(day, day, wanted))
    hour = func.extract("hour", _local(Sale.sold_at))
    hours = {
        int(h): Decimal(t)
        for h, t in db.execute(
            select(hour, func.sum(Sale.total)).where(Sale.id.in_(sales)).group_by(hour)
        ).all()
    }
    first = min([8, *hours])
    last = max([22, *hours])
    view.hours = [(h, hours.get(h, ZERO)) for h in range(first, last + 1)]
    low, high = _bounds(day, day)
    refunds = select(func.count(), func.coalesce(func.sum(Refund.total), 0)).where(
        Refund.created_at >= low, Refund.created_at < high
    )
    if wanted:
        refunds = refunds.where(Refund.branch_id == wanted)
    count, amount = db.execute(refunds).one()
    view.refund_count, view.refunds = int(count), Decimal(amount)
    shifts = shift_report(db, actor, Filters(day, day, wanted))
    view.cash_difference = sum((r.difference or ZERO for r in shifts.rows), ZERO)
    view.branches = _branches(db, actor, day, wanted)
    view.attention = _attention(db, actor, wanted)
    return view


def _branches(
    db: Session, actor: Actor, day: date, wanted: uuid.UUID | None
) -> list[dict[str, Any]]:
    by_branch = sales_report(db, actor, Filters(day, day, wanted, None, "branch"))
    live: dict[uuid.UUID, int] = defaultdict(int)
    counted: dict[uuid.UUID, int] = defaultdict(int)
    for branch_id, status in db.execute(
        select(Shift.branch_id, Shift.status).where(Shift.status != "posted")
    ).all():
        if status == "counted":
            counted[branch_id] += 1
        else:
            live[branch_id] += 1
    return [
        {
            "name": r.label,
            "sales": r.sales,
            "net": r.net,
            "average": (r.net / r.sales).quantize(common.CENT) if r.sales else ZERO,
            "open_shifts": live.get(uuid.UUID(r.key), 0),
            "to_approve": counted.get(uuid.UUID(r.key), 0),
        }
        for r in by_branch.rows
    ]


def _attention(
    db: Session, actor: Actor, branch_id: uuid.UUID | None
) -> list[tuple[str, str, int]]:
    def count(model: Any, *where: Any) -> int:
        query = select(func.count()).select_from(model).where(*where)
        if branch_id is not None:
            query = query.where(model.branch_id == branch_id)
        return db.scalar(query) or 0

    items = [
        (
            "shift count",
            "shift counts",
            "to approve",
            "/pos",
            count(Shift, Shift.status == "counted"),
        ),
        (
            "late offline sale",
            "late offline sales",
            "waiting",
            "/pos/offline",
            count(OfflineSale, OfflineSale.status == "waiting"),
        ),
        (
            "shortfall",
            "shortfalls",
            "open",
            "/pos/shortfalls",
            count(Shortfall, Shortfall.status == "open"),
        ),
        (
            "incoming bot order",
            "incoming bot orders",
            "to accept",
            "/pos",
            count(BotOrder, BotOrder.status == "incoming"),
        ),
    ]
    return [
        (f"{n} {one if n == 1 else many} {tail}", link, n)
        for one, many, tail, link, n in items
        if n
    ]


# ------------------------------------------------------------------ CSV


def _csv(header: list[str], rows: list[list[Any]]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8-sig")


def _money(value: Decimal | None) -> str:
    return f"{value:.2f}" if value is not None else ""


def sales_csv(report: SalesReport) -> bytes:
    group = GROUPS.get(report.filters.group, "Group")
    rows = [
        [
            r.label,
            r.detail,
            r.sales,
            f"{r.quantity.normalize():f}",
            _money(r.gross),
            _money(r.discounts),
            _money(r.refunds),
            _money(r.net),
            _money(r.vat),
            _money(r.cost),
            f"{r.margin}" if r.margin is not None else "",
        ]
        for r in [*report.rows, report.total]
    ]
    return _csv(
        [
            group,
            "Detail",
            "Sales",
            "Quantity",
            "Gross",
            "Discounts",
            "Refunds",
            "Net sales",
            "VAT",
            "Cost",
            "Margin %",
        ],
        rows,
    )


def tax_csv(report: TaxReport) -> bytes:
    return _csv(
        [
            "Branch",
            "Goods (VAT incl.)",
            "VAT on goods",
            "Service charge",
            "VAT in service charge",
            "Consumption tax",
            "Delivery fees",
            "VAT in delivery fees",
            "Refunded VAT",
            "VAT output",
            "Consumption tax payable",
        ],
        [
            [
                r.branch,
                _money(r.goods),
                _money(r.goods_vat),
                _money(r.service_charge),
                _money(r.service_vat),
                _money(r.consumption_tax),
                _money(r.delivery_fees),
                _money(r.delivery_vat),
                _money(r.refunded_vat),
                _money(r.vat_output),
                _money(r.consumption_payable),
            ]
            for r in [*report.rows, report.total]
        ],
    )


def shifts_csv(report: ShiftReport) -> bytes:
    tz = _tz()
    return _csv(
        [
            "Till",
            "Cashier",
            "Day",
            "Opened",
            "Counted",
            "Sales",
            "Takings",
            "Expected cash",
            "Counted cash",
            "Difference",
            "Status",
            "Decided by",
        ],
        [
            [
                r.till,
                r.cashier,
                r.shift.business_day.isoformat(),
                r.shift.opened_at.astimezone(tz).strftime("%H:%M"),
                r.shift.counted_at.astimezone(tz).strftime("%H:%M") if r.shift.counted_at else "",
                r.sales,
                _money(r.takings),
                _money(r.expected),
                _money(r.shift.counted_cash),
                _money(r.difference),
                selling.STATUS_LABELS[r.shift.status],
                r.decided_by or "",
            ]
            for r in report.rows
        ],
    )
