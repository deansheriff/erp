"""What the forecasts look at in finance (ADR 0043, 20b): cash today, what customers owe
and how late they usually pay, bills, purchase orders and tax still to pay, recurring
journals that move cash, and what's on order. Facts only: the forecasts module decides what
they mean and who sees them. No permission is checked here; nothing is shown."""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.modules.finance import payables, purchasing, receivables, recurring, tax
from app.modules.finance.models import (
    Account,
    Allocation,
    Customer,
    FiscalYear,
    GoodsReceipt,
    GoodsReceiptLine,
    Journal,
    JournalLine,
    PurchaseLine,
    PurchaseOrder,
    Receipt,
    RecurringJournal,
    RecurringLine,
    SalesDocument,
    Supplier,
    TaxReturn,
)

ZERO = Decimal(0)
CENT = Decimal("0.01")


def cash_today(db: Session, today: date) -> Decimal:
    """The posted ledger balance of every cash and bank account."""
    return db.scalar(
        select(func.coalesce(func.sum(JournalLine.debit - JournalLine.credit), 0))
        .join(Journal, Journal.id == JournalLine.journal_id)
        .join(Account, Account.id == JournalLine.account_id)
        .where(
            Journal.status == "posted", Journal.journal_date <= today, Account.cash_flow == "cash"
        )
    ) or Decimal("0.00")


# ------------------------------------------------------------------ customers


@dataclass(frozen=True, slots=True)
class Owed:
    invoice_id: uuid.UUID
    number: str
    customer_id: uuid.UUID
    due: date
    balance: Decimal

    def days_late(self, today: date) -> int:
        return (today - self.due).days


def owed(db: Session, today: date) -> list[Owed]:
    """Issued invoices with something left to pay, oldest due first, after each customer's
    unallocated receipts and credit notes have paid off their oldest."""
    invoices = receivables._issued_invoices(db, None, today)
    paid = receivables.paid_amounts(db, [i.id for i in invoices])
    ids = list({i.customer_id for i in invoices})
    balances = receivables.balances(db, ids, today=today) if ids else {}
    left = {i.id: i.total - paid.get(i.id, ZERO) for i in invoices}
    credit: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    for i in invoices:
        credit[i.customer_id] += left[i.id]
    for customer_id, (balance, _) in balances.items():
        credit[customer_id] -= balance
    out = []
    for i in invoices:
        used = min(max(credit[i.customer_id], ZERO), left[i.id])
        credit[i.customer_id] -= used
        if left[i.id] - used > 0:
            out.append(
                Owed(
                    i.id, i.number or "", i.customer_id, i.due_date or i.doc_date, left[i.id] - used
                )
            )
    return out


def days_late(db: Session, since: date) -> dict[uuid.UUID, list[int]]:
    """By customer: how many days late each invoice they paid off since then was (0 when on
    time or early). The day is the last receipt's; one settled only by credit notes isn't a
    payment, so it doesn't count."""
    settled = (
        select(
            Allocation.invoice_id,
            func.sum(Allocation.amount).label("amount"),
            func.max(Receipt.receipt_date).label("paid_on"),
        )
        .outerjoin(Receipt, Receipt.id == Allocation.receipt_id)
        .group_by(Allocation.invoice_id)
        .subquery()
    )
    out: dict[uuid.UUID, list[int]] = defaultdict(list)
    for customer_id, due, doc_date, paid_on in db.execute(
        select(
            SalesDocument.customer_id,
            SalesDocument.due_date,
            SalesDocument.doc_date,
            settled.c.paid_on,
        )
        .join(settled, settled.c.invoice_id == SalesDocument.id)
        .where(
            SalesDocument.kind == "invoice",
            SalesDocument.status == "issued",
            settled.c.amount >= SalesDocument.total,
            settled.c.paid_on >= since,
        )
    ).all():
        out[customer_id].append(max((paid_on - (due or doc_date)).days, 0))
    return dict(out)


def invoiced(db: Session, since: date, today: date) -> dict[uuid.UUID, Decimal]:
    """By customer: invoices issued since then, less credit notes."""
    out: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    for customer_id, kind, total in db.execute(
        select(SalesDocument.customer_id, SalesDocument.kind, func.sum(SalesDocument.total))
        .where(
            SalesDocument.kind.in_(("invoice", "credit_note")),
            SalesDocument.status == "issued",
            SalesDocument.doc_date > since,
            SalesDocument.doc_date <= today,
        )
        .group_by(SalesDocument.customer_id, SalesDocument.kind)
    ).all():
        out[customer_id] += total if kind == "invoice" else -total
    return dict(out)


@dataclass(frozen=True, slots=True)
class CreditFacts:
    id: uuid.UUID
    code: str
    name: str
    terms: int
    limit: Decimal | None
    balance: Decimal  # invoices less receipts and credit notes
    is_active: bool


def credit_facts(
    db: Session, today: date, *, ids: set[uuid.UUID] | None = None, limited: bool = False
) -> list[CreditFacts]:
    """Customers by name; `limited` asks only for those with a credit limit."""
    query = select(Customer).order_by(Customer.name)
    if ids is not None:
        query = query.where(Customer.id.in_(ids))
    if limited:
        query = query.where(Customer.credit_limit.is_not(None))
    rows = list(db.scalars(query))
    balances = receivables.balances(db, [c.id for c in rows], today=today) if rows else {}
    return [
        CreditFacts(
            c.id,
            c.code,
            c.name,
            c.payment_terms_days,
            c.credit_limit,
            balances[c.id][0],
            c.is_active,
        )
        for c in rows
    ]


@dataclass(frozen=True, slots=True)
class LastInvoice:
    id: uuid.UUID
    number: str
    people: tuple[uuid.UUID | None, ...]  # who drafted and issued it


def last_invoices(db: Session, customer_ids: set[uuid.UUID]) -> dict[uuid.UUID, LastInvoice]:
    """Each customer's newest issued invoice."""
    out: dict[uuid.UUID, LastInvoice] = {}
    for doc in db.scalars(
        select(SalesDocument)
        .where(
            SalesDocument.customer_id.in_(customer_ids),
            SalesDocument.kind == "invoice",
            SalesDocument.status == "issued",
        )
        .order_by(SalesDocument.issued_at.desc(), SalesDocument.number.desc())
    ):
        out.setdefault(
            doc.customer_id, LastInvoice(doc.id, doc.number or "", (doc.created_by, doc.issued_by))
        )
    return out


# ------------------------------------------------------------------ money going out


@dataclass(frozen=True, slots=True)
class Due:
    day: date
    amount: Decimal
    stock: bool = False  # goods for stock, on a purchase order


def bills_due(db: Session, today: date) -> list[Due]:
    """Posted bills with something left to pay, whatever tax will be withheld: that part is
    paid to the tax office instead."""
    bills = payables._posted_bills(db, None, today)
    paid = payables.paid_amounts(db, [b.id for b in bills])
    return [
        Due(b.due_date or b.bill_date, b.total - paid.get(b.id, ZERO))
        for b in bills
        if b.total > paid.get(b.id, ZERO)
    ]


def _open_lines(
    db: Session, status: str = "approved"
) -> list[tuple[PurchaseLine, PurchaseOrder, int]]:
    """The lines of approved (or draft) orders, with the supplier's payment terms."""
    rows = db.execute(
        select(PurchaseLine, PurchaseOrder, Supplier.payment_terms_days)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseLine.order_id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .where(PurchaseOrder.status == status)
    ).all()
    return [(line, order, terms) for line, order, terms in rows]


def orders_not_billed(db: Session, today: date, lead_days: int) -> list[Due]:
    """What approved purchase orders will still be billed for, VAT included. It's due the
    supplier's terms after the delivery: the expected date, or the order date plus the usual
    delivery time, and never before today."""
    lines = _open_lines(db)
    billed = purchasing.billed_quantities(db, [line.id for line, _, _ in lines])
    out = []
    for line, order, terms in lines:
        left = line.quantity - billed.get(line.id, ZERO)
        if left <= 0:
            continue
        delivered = max(order.expected_date or order.order_date + timedelta(days=lead_days), today)
        amount = left * line.unit_price * (100 + line.vat_rate) / 100
        out.append(
            Due(
                delivered + timedelta(days=terms),
                amount.quantize(CENT, rounding=ROUND_HALF_UP),
                line.item_id is not None,
            )
        )
    return out


def tax_due(db: Session, today: date) -> list[Due]:
    """VAT and withholding tax owed for each month not yet marked paid, this month so far
    included, on the return's due day. A month with nothing owed adds nothing."""
    first = db.scalar(select(func.min(FiscalYear.start_date)))
    if first is None:
        return []
    out = []
    for kind in ("vat", "wht"):
        saved = {
            r.period_start: r for r in db.scalars(select(TaxReturn).where(TaxReturn.tax == kind))
        }
        month = first.replace(day=1)
        while month <= today:
            found = saved.get(month)
            if found is None or found.status != "paid":
                row = tax._row(db, kind, month, found, today)
                if row.net > 0:
                    out.append(Due(row.due, row.net))
            month = tax._next_month(month)
    return out


def recurring_cash(db: Session, until: date) -> list[Due]:
    """Recurring journals' cash and bank lines on each of their next dates. Money in is
    negative here, because the rest of this list is money out."""
    cash = dict(
        db.execute(
            select(RecurringLine.recurring_id, func.sum(RecurringLine.credit - RecurringLine.debit))
            .join(Account, Account.id == RecurringLine.account_id)
            .where(Account.cash_flow == "cash")
            .group_by(RecurringLine.recurring_id)
        ).all()
    )
    out = []
    for row in db.scalars(
        select(RecurringJournal).where(
            RecurringJournal.is_active,
            RecurringJournal.next_date.is_not(None),
            RecurringJournal.id.in_(cash),
        )
    ):
        day = row.next_date
        while (
            day is not None
            and day <= until
            and (row.last_month is None or day.replace(day=1) <= row.last_month)
        ):
            if cash[row.id]:
                out.append(Due(day, cash[row.id]))
            day = recurring._month_day(recurring._next_month(day), row.day_of_month)
    return out


# ------------------------------------------------------------------ stock on order


Place = tuple[uuid.UUID, uuid.UUID]  # item, warehouse


def on_order(db: Session, *, draft: bool = False) -> dict[Place, Decimal]:
    """What approved orders still have to deliver, by item and warehouse; or what draft
    orders ask for."""
    status = "draft" if draft else "approved"
    lines = [line for line, _, _ in _open_lines(db, status) if line.item_id and line.warehouse_id]
    received = purchasing.received_quantities(db, [line.id for line in lines])
    out: dict[Place, Decimal] = defaultdict(lambda: ZERO)
    for line in lines:
        left = line.quantity - received.get(line.id, ZERO)
        if left > 0 and line.item_id and line.warehouse_id:
            out[line.item_id, line.warehouse_id] += left
    return dict(out)


def delivery_days(db: Session, orders: int) -> dict[uuid.UUID, list[int]]:
    """By item: the days from order to first receipt on its newest `orders` orders."""
    out: dict[uuid.UUID, list[int]] = defaultdict(list)
    for item_id, ordered, arrived in db.execute(
        select(PurchaseLine.item_id, PurchaseOrder.order_date, func.min(GoodsReceipt.received_on))
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseLine.order_id)
        .join(GoodsReceiptLine, GoodsReceiptLine.line_id == PurchaseLine.id)
        .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptLine.receipt_id)
        .where(PurchaseLine.item_id.is_not(None))
        .group_by(PurchaseLine.item_id, PurchaseOrder.id)
        .order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.id)
    ).all():
        if item_id and len(out[item_id]) < orders:
            out[item_id].append(max((arrived - ordered).days, 0))
    return dict(out)


def last_prices(db: Session) -> dict[uuid.UUID, Decimal]:
    """By item: the unit price on its newest approved order, VAT excluded."""
    rows = db.execute(
        select(PurchaseLine.item_id, PurchaseLine.unit_price)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseLine.order_id)
        .where(PurchaseLine.item_id.is_not(None), PurchaseOrder.status.in_(("approved", "closed")))
        .ext(distinct_on(PurchaseLine.item_id))
        .order_by(PurchaseLine.item_id, PurchaseOrder.order_date.desc(), PurchaseOrder.id)
    ).all()
    return {item_id: price for item_id, price in rows if item_id}
