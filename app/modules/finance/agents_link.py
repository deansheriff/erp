"""What the AI workforce drafts in finance (ADR 0041, 18e): suppliers, supplier bills
(direct, or from a purchase order) and customer invoices. Each runs the module's own
service as the person confirming the draft, so its checks and permissions apply; these
only turn the draft's text into the services' inputs, and offer the choices and the
facts a draft is built from."""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authz import engine
from app.core.errors import NotFound, ValidationFailed
from app.identity.schemas import Actor
from app.modules.finance import bills, purchasing, sales, stock_link, suppliers, tax
from app.modules.finance.models import PurchaseOrder, SalesDocument, SalesLine

Rows = list[dict[str, str]]


def _choices(rows: list[tuple[uuid.UUID, str]]) -> list[tuple[str, str]]:
    return [(str(i), label) for i, label in rows]


def supplier_options(db: Session) -> list[tuple[str, str]]:
    return _choices(suppliers.choices(db))


def cost_account_options(db: Session) -> list[tuple[str, str]]:
    return [(str(a.id), f"{a.code} {a.name}") for a in purchasing.cost_accounts(db)]


def income_account_options(db: Session) -> list[tuple[str, str]]:
    return [(str(a.id), f"{a.code} {a.name}") for a in sales.income_accounts(db)]


def wht_options(db: Session) -> list[tuple[str, str]]:
    return [(str(w.id), w.name) for w in tax.wht_types(db, active_only=True)]


def vat_options(db: Session) -> list[tuple[str, str]]:
    return list(sales.VAT_LABELS.items())


def item_options(db: Session) -> list[tuple[str, str]]:
    return [(str(i.id), i.label) for i in stock_link.link().items(db) if i.is_active]


def warehouse_options(db: Session) -> list[tuple[str, str]]:
    return _choices(stock_link.link().warehouses(db))


def _day(text: str, key: str, errors: dict[str, str]) -> date | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        errors[key] = "Enter a date like 2027-01-05."
        return None


# ------------------------------------------------------------------ suppliers


def save_supplier(db: Session, actor: Actor, values: dict[str, str]) -> uuid.UUID:
    data = suppliers.SupplierInput(
        name=values.get("name", ""),
        kind=values.get("kind") or "company",
        email=values.get("email", ""),
        phone=values.get("phone", ""),
        address=values.get("address", ""),
        tin=values.get("tin", ""),
        payment_terms_days=values.get("payment_terms_days", ""),
        wht_type_id=values.get("wht_type_id", ""),
        bank_name=values.get("bank_name", ""),
        bank_code=values.get("bank_code", ""),
        account_number=values.get("account_number", ""),
        account_name=values.get("account_name", ""),
        is_active=True,
    )
    return suppliers.save(db, actor, None, data)


# ------------------------------------------------------------------ purchase orders


@dataclass(frozen=True, slots=True)
class OrderLine:
    id: uuid.UUID
    description: str
    account_id: uuid.UUID
    to_bill: Decimal
    unit_price: Decimal
    vat_code: str


@dataclass(frozen=True, slots=True)
class OrderToBill:
    id: uuid.UUID
    number: str
    supplier_id: uuid.UUID
    status: str
    lines: list[OrderLine]


def order_to_bill(db: Session, number: str) -> OrderToBill | None:
    """An order by its number, with what's been received and not yet billed."""
    order = db.scalars(
        select(PurchaseOrder).where(PurchaseOrder.number == number.strip().upper())
    ).first()
    if order is None:
        return None
    done = purchasing.progress(db, order.id)
    return OrderToBill(
        order.id,
        order.number or "",
        order.supplier_id,
        order.status,
        [
            OrderLine(
                line.id,
                line.description,
                line.account_id,
                done[line.id].to_bill,
                line.unit_price,
                line.vat_code,
            )
            for line in purchasing.order_lines(db, order.id)
            if done[line.id].to_bill > 0
        ],
    )


# ------------------------------------------------------------------ bills


def save_bill(
    db: Session, actor: Actor, values: dict[str, str], lines: Rows, *, today: date
) -> uuid.UUID:
    """A draft bill: from its purchase order when it names one (its lines then keep the
    order's accounts), otherwise a direct bill."""
    errors: dict[str, str] = {}
    bill_date = _day(values.get("bill_date", ""), "bill_date", errors)
    due_date = _day(values.get("due_date", ""), "due_date", errors)
    if errors:
        raise ValidationFailed(field_errors=errors)
    order_id = uuid.UUID(values["order_id"]) if values.get("order_id") else None
    bill_id = bills.bill_from_order(db, actor, order_id, today=today) if order_id else None
    data = bills.BillInput(
        kind="bill",
        supplier_id=values.get("supplier_id", ""),
        supplier_reference=values.get("supplier_reference", ""),
        bill_date=bill_date,
        due_date=due_date,
        wht_type_id=values.get("wht_type_id", ""),
        memo=values.get("memo", ""),
        lines=[
            bills.BillLineInput(
                order_line_id=r.get("order_line_id", ""),
                description=r.get("description", ""),
                account_id=r.get("account_id", ""),
                cost_centre_id="",
                quantity=r.get("quantity", "") or "1",
                unit_price=r.get("unit_price", ""),
                vat_code=r.get("vat_code", "") or "standard",
            )
            for r in lines
        ],
    )
    return bills.save_bill(db, actor, bill_id, data)


# ------------------------------------------------------------------ invoices


def save_invoice(db: Session, actor: Actor, values: dict[str, str], lines: Rows) -> uuid.UUID:
    errors: dict[str, str] = {}
    doc_date = _day(values.get("doc_date", ""), "doc_date", errors)
    due_date = _day(values.get("due_date", ""), "due_date", errors)
    if errors:
        raise ValidationFailed(field_errors=errors)
    data = sales.DocumentInput(
        kind="invoice",
        customer_id=values.get("customer_id", ""),
        doc_date=doc_date,
        due_date=due_date,
        valid_until=None,
        reference=values.get("reference", ""),
        memo=values.get("memo", ""),
        stamp_duty_type_id="",
        lines=[
            sales.LineInput(
                description=r.get("description", ""),
                account_id=r.get("account_id", ""),
                cost_centre_id="",
                quantity=r.get("quantity", "") or "1",
                unit_price=r.get("unit_price", ""),
                vat_code=r.get("vat_code", "") or "standard",
                item_id=r.get("item_id", ""),
                warehouse_id=r.get("warehouse_id", ""),
            )
            for r in lines
        ],
    )
    return sales.save_draft(db, actor, None, data)


@dataclass(frozen=True, slots=True)
class LastSale:
    unit_price: Decimal
    account_id: uuid.UUID
    vat_code: str
    to_this_customer: bool


def last_sale(
    db: Session, *, customer_id: uuid.UUID | None, item_id: uuid.UUID | None, description: str
) -> LastSale | None:
    """The price an item (or, without one, a line with the same description) was last
    invoiced at: to this customer if ever, else to anyone. Drafts and cancelled
    invoices don't count."""
    if item_id is None and not description.strip():
        return None
    query = (
        select(SalesLine, SalesDocument.customer_id)
        .join(SalesDocument, SalesDocument.id == SalesLine.document_id)
        .where(
            SalesDocument.kind == "invoice",
            SalesDocument.status.not_in(("draft", "cancelled")),
        )
        .order_by(SalesDocument.doc_date.desc(), SalesLine.id.desc())
    )
    if item_id is not None:
        query = query.where(SalesLine.item_id == item_id)
    else:
        query = query.where(SalesLine.description.ilike(description.strip()))
    found = db.execute(query.limit(200)).all()
    mine = [line for line, cid in found if customer_id and cid == customer_id]
    pick = mine[0] if mine else (found[0][0] if found else None)
    if pick is None:
        return None
    return LastSale(pick.unit_price, pick.account_id, pick.vat_code, bool(mine))


def check_order(order: OrderToBill | None, supplier_id: str) -> None:
    if order is None:
        raise NotFound()
    if supplier_id and str(order.supplier_id) != supplier_id:
        raise ValidationFailed(
            field_errors={"order_id": "This purchase order is for another supplier."}
        )


# ------------------------------------------------------------------ accounts, for replies (18f)


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def customer_account(
    db: Session, actor: Actor, customer_id: uuid.UUID, *, today: date
) -> dict[str, object]:
    """What a reply to a customer can draw on: contact details, what they owe, their open
    invoices and their latest documents, each with a link. Checks `finance.customer.read`
    (and `finance.sales.read` for the documents)."""
    from app.modules.finance import customers, receivables  # noqa: PLC0415

    row = customers.get(db, actor, customer_id)
    summary = receivables.customer_summary(db, customer_id, today=today)
    out: dict[str, object] = {
        "name": row.name,
        "code": row.code,
        "email": row.email,
        "phone": row.phone,
        "balance": _money(summary.balance),
        "overdue": _money(summary.overdue),
        "unallocated_payments": _money(summary.unallocated),
        "link": f"/finance/customers/{row.id}",
    }
    out["open_invoices"] = [
        {
            "number": i.number,
            "date": i.doc_date.isoformat(),
            "due": i.due_date.isoformat(),
            "total": _money(i.total),
            "balance": _money(i.balance),
            "days_overdue": i.days_overdue,
            "link": f"/finance/sales/{i.id}",
        }
        for i in receivables.open_invoices(db, customer_id, as_at=today)[:20]
    ]
    if engine.check(db, actor.user_id, sales.READ):
        recent = db.scalars(
            select(SalesDocument)
            .where(SalesDocument.customer_id == customer_id, SalesDocument.status != "draft")
            .order_by(SalesDocument.doc_date.desc())
            .limit(8)
        )
        out["recent_documents"] = [
            {
                "kind": d.kind,
                "number": d.number,
                "date": d.doc_date.isoformat(),
                "status": d.status,
                "link": f"/finance/sales/{d.id}",
            }
            for d in recent
        ]
    return out


def supplier_account(
    db: Session, actor: Actor, supplier_id: uuid.UUID, *, today: date
) -> dict[str, object]:
    """What a reply to a supplier can draw on: what's owed to them, their open bills and
    their open purchase orders. Checks `finance.supplier.read` (and
    `finance.purchase.read` for orders). Bank details are never included."""
    from app.modules.finance import payables  # noqa: PLC0415

    row = suppliers.get(db, actor, supplier_id)
    summary = payables.supplier_summary(db, supplier_id, today=today)
    out: dict[str, object] = {
        "name": row.name,
        "code": row.code,
        "email": row.email,
        "phone": row.phone,
        "owed_to_them": _money(summary.owed),
        "overdue": _money(summary.overdue),
        "link": f"/finance/suppliers/{row.id}",
    }
    out["open_bills"] = [
        {
            "number": b.number,
            "their_reference": b.supplier_reference,
            "date": b.bill_date.isoformat(),
            "due": b.due_date.isoformat(),
            "total": _money(b.total),
            "balance": _money(b.balance),
            "days_overdue": b.days_overdue,
            "link": f"/finance/bills/{b.id}",
        }
        for b in payables.open_bills(db, supplier_id, as_at=today)[:20]
    ]
    if engine.check(db, actor.user_id, purchasing.READ):
        out["open_orders"] = [
            {"number": number, "status": status, "link": f"/finance/purchase-orders/{oid}"}
            for oid, number, status in purchasing.open_orders_for(db, supplier_id)[:10]
        ]
    return out
