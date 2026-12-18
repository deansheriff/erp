"""Finance drafts (ADR 0041, 18e): a new supplier, a supplier bill (from details, an
invoice PDF or photo, or its purchase order), a customer invoice and expense-claim lines.

Each runs the module's own service as the person confirming it, so its checks and
permissions apply. Rules agreed for 18e:
- A bill from a supplier not on file drafts the supplier too, with its bank details left
  for the person; the bill then refers to that draft (draft:N).
- A bill naming a purchase order takes its lines from the order (what's received and not
  yet billed); where the invoice's quantity or price differs, the draft says so.
- An invoice line without a price gets the last price this customer was invoiced for the
  item, else the item's last invoiced price, marked Suggested.
- Expense lines go on the person's own draft claim (a new one if they have none); they
  submit it themselves. A receipt already claimed, or the same amount on the same day,
  is flagged.
"""

import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ValidationFailed
from app.core.formatting import format_money
from app.files import service as files
from app.identity.schemas import Actor
from app.modules.agents.tools import Context
from app.modules.agents.tools.drafting import (
    DraftKind,
    FormField,
    Resolve,
    draft_kind,
    match,
    resolve_choice,
    resolve_rows,
    rows,
    set_rows,
)
from app.modules.expenses import service as expenses
from app.modules.finance import service as finance

link = finance.agents


def customer_choices(db: Session) -> list[tuple[str, str]]:
    return [(str(i), label) for i, label in finance.customer_choices(db)]


def _uuid(text: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(text) if text else None
    except ValueError:
        return None


def _amount(text: str) -> Decimal | None:
    try:
        return Decimal(str(text).replace(",", "").replace("₦", "").strip())
    except (InvalidOperation, ValueError):
        return None


def _naira(value: Decimal) -> str:
    return format_money(value)


def _when(text: str) -> date | None:
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        return None


VAT = FormField(
    "vat_code",
    "VAT",
    "select",
    choices=link.vat_options,
    description="standard, zero or exempt; standard if the document shows VAT",
)


# ------------------------------------------------------------------ new supplier


def _apply_supplier(
    db: Session, actor: Actor, values: dict[str, str], resolve: Resolve
) -> tuple[str | None, str | None]:
    supplier_id = link.save_supplier(db, actor, values)
    return str(supplier_id), f"/finance/suppliers/{supplier_id}"


NEW_SUPPLIER = draft_kind(
    DraftKind(
        tool="draft_new_supplier",
        noun="New supplier",
        fields=(
            FormField("name", "Name", required=True),
            FormField(
                "kind",
                "Company or individual",
                "select",
                choices=lambda db: [("company", "Company"), ("individual", "Individual")],
            ),
            FormField("email", "Email", "email"),
            FormField("phone", "Phone"),
            FormField("address", "Address", "textarea"),
            FormField("tin", "TIN", description="Tax identification number, if shown"),
            FormField(
                "payment_terms_days",
                "Payment terms (days)",
                "number",
                description="Days to pay, e.g. 30 for 'Net 30'",
            ),
            FormField(
                "wht_type_id",
                "Withholding tax",
                "select",
                choices=link.wht_options,
                description="Withholding tax type name, only if the person said",
            ),
            FormField("bank_name", "Bank", blank=True),
            FormField("bank_code", "Bank code", blank=True),
            FormField("account_number", "Account number", blank=True),
            FormField("account_name", "Account name", blank=True),
        ),
        title=lambda v: f"New supplier: {v.get('name', '')}",
        apply=_apply_supplier,
        prepare=lambda db, v: [
            *resolve_choice(
                db,
                v,
                "kind",
                lambda _db: [("company", "Company"), ("individual", "Individual")],
                "kind",
            ),
            *resolve_choice(db, v, "wht_type_id", link.wht_options, "withholding tax type"),
        ],
        icon="truck",
    ),
    description=(
        "Draft a new supplier from their invoice or details. Bank details aren't fields: the "
        "person adds them. Only when find_suppliers shows they aren't on file. Returns a "
        "reference like draft:1 to use as the supplier on a bill drafted after it."
    ),
    permission="finance.supplier.manage",
    data_kind="business_records",
    area="Suppliers",
)


# ------------------------------------------------------------------ supplier bill

BILL_LINES = (
    FormField("description", "Description", description="What the line is for"),
    FormField(
        "account_id",
        "Account",
        "select",
        choices=link.cost_account_options,
        description="Expense or cost account name; leave empty on a bill from an order",
    ),
    FormField("quantity", "Qty", "number"),
    FormField("unit_price", "Unit price", "number", description="Before VAT"),
    VAT,
    FormField("order_line_id", "Order line", "hidden"),
)


def _prepare_bill(db: Session, values: dict[str, str]) -> list[str]:
    notes = resolve_choice(db, values, "supplier_id", link.supplier_options, "supplier")
    notes += resolve_choice(db, values, "wht_type_id", link.wht_options, "withholding tax type")
    number = values.get("order_id", "")
    if number:
        order = link.order_to_bill(db, number)
        if order is None or order.status != "approved":
            values["order_id"] = ""
            notes.append(f"Couldn't find an approved purchase order {number}; check it.")
        else:
            notes += _from_order(values, order)
            values["order_id"] = str(order.id)
            if not values.get("supplier_id") or values["supplier_id"].startswith("draft:"):
                values["supplier_id"] = str(order.supplier_id)
            elif values["supplier_id"] != str(order.supplier_id):
                notes.append(f"{order.number} is for another supplier; check the supplier.")
    if not values.get("order_id"):  # order lines only come from the order
        set_rows(values, "lines", [{**r, "order_line_id": ""} for r in rows(values, "lines")])
    return notes + resolve_rows(
        db,
        values,
        "lines",
        {
            "account_id": (link.cost_account_options, "account"),
            "vat_code": (link.vat_options, "VAT code"),
        },
    )


def _from_order(values: dict[str, str], order: Any) -> list[str]:
    """The bill's lines from the order; the invoice's own lines only to compare."""
    invoiced = rows(values, "lines")
    notes = []
    if not order.lines:
        notes.append(f"Nothing received on {order.number} is waiting to be billed.")
    kept = []
    for line in order.lines:
        kept.append(
            {
                "description": line.description,
                "account_id": str(line.account_id),
                "quantity": f"{line.to_bill.normalize():f}",
                "unit_price": f"{line.unit_price:.2f}",
                "vat_code": line.vat_code,
                "order_line_id": str(line.id),
            }
        )
        said = match(
            [(str(n), r.get("description", "")) for n, r in enumerate(invoiced)],
            line.description,
        )
        if said is None:
            continue
        row = invoiced[int(said)]
        quantity, price = _amount(row.get("quantity", "")), _amount(row.get("unit_price", ""))
        if quantity is not None and quantity != line.to_bill:
            notes.append(
                f"{line.description}: the invoice says {quantity.normalize():f}; "
                f"{line.to_bill.normalize():f} received and not yet billed."
            )
        if price is not None and price != line.unit_price:
            notes.append(
                f"{line.description}: the invoice price is {_naira(price)}; the order's is "
                f"{_naira(line.unit_price)}."
            )
    matched = {line.description.lower() for line in order.lines}
    for row in invoiced:
        text = row.get("description", "")
        if text and not any(text.lower() in m or m in text.lower() for m in matched):
            notes.append(f"“{text}” is on the invoice but not on {order.number}.")
    set_rows(values, "lines", kept)
    return notes


def _apply_bill(
    db: Session, actor: Actor, values: dict[str, str], resolve: Resolve
) -> tuple[str | None, str | None]:
    supplier = values.get("supplier_id", "")
    if supplier:
        values = {**values, "supplier_id": str(resolve(supplier))}
    bill_id = link.save_bill(db, actor, values, rows(values, "lines"), today=clock.today())
    return str(bill_id), f"/finance/bills/{bill_id}"


SUPPLIER_BILL = draft_kind(
    DraftKind(
        tool="draft_supplier_bill",
        noun="Supplier bill",
        fields=(
            FormField(
                "supplier_id",
                "Supplier",
                "select",
                required=True,
                choices=link.supplier_options,
                description="Supplier name, or draft:N for a supplier drafted first",
            ),
            FormField(
                "supplier_reference",
                "Supplier's invoice number",
                required=True,
            ),
            FormField("bill_date", "Invoice date", "date", required=True, description="YYYY-MM-DD"),
            FormField("due_date", "Due date", "date", description="YYYY-MM-DD, if shown"),
            FormField(
                "order_id",
                "Purchase order",
                description="The purchase order number if the invoice names one, like PO-00012",
            ),
            FormField("wht_type_id", "Withholding tax", "select", choices=link.wht_options),
            FormField("memo", "Memo"),
            FormField(
                "lines",
                "Lines",
                "lines",
                required=True,
                columns=BILL_LINES,
                description="The invoice's lines as shown",
            ),
        ),
        title=lambda v: f"Supplier bill: {v.get('supplier_reference', '')}",
        apply=_apply_bill,
        prepare=_prepare_bill,
        icon="receipt",
    ),
    description=(
        "Draft a supplier bill from an invoice (details, or an attached PDF or photo). If the "
        "supplier isn't on file, draft_new_supplier first and use its draft:N. If the invoice "
        "names a purchase order, give its number: the lines then come from the order and any "
        "difference is noted. Confirming saves a draft bill for approval."
    ),
    permission="finance.purchase.create",
    data_kind="business_records",
    area="Supplier bills",
)


# ------------------------------------------------------------------ customer invoice

INVOICE_LINES = (
    FormField("description", "Description"),
    FormField(
        "item_id",
        "Stock item",
        "select",
        choices=link.item_options,
        description="Stock item code or name, if it's a stock item",
    ),
    FormField(
        "warehouse_id",
        "Warehouse",
        "select",
        choices=link.warehouse_options,
        description="Warehouse name, for a stock item",
    ),
    FormField(
        "account_id",
        "Income account",
        "select",
        choices=link.income_account_options,
        description="Income account name",
    ),
    FormField("quantity", "Qty", "number"),
    FormField(
        "unit_price",
        "Unit price",
        "number",
        description="Before VAT; empty unless the person gave a price",
    ),
    VAT,
)


def _prepare_invoice(db: Session, values: dict[str, str]) -> list[str]:
    notes = resolve_choice(db, values, "customer_id", customer_choices, "customer")
    notes += resolve_rows(
        db,
        values,
        "lines",
        {
            "item_id": (link.item_options, "stock item"),
            "warehouse_id": (link.warehouse_options, "warehouse"),
            "account_id": (link.income_account_options, "income account"),
            "vat_code": (link.vat_options, "VAT code"),
        },
    )
    return notes


def _price_lines(ctx: Context, values: dict[str, str]) -> tuple[list[str], list[str]]:
    """Prices the person didn't give: the last this customer was invoiced, else the
    item's last invoiced price. Marked Suggested."""
    customer = _uuid(values.get("customer_id", ""))
    found = rows(values, "lines")
    filled, notes = [], []
    for n, row in enumerate(found):
        if row.get("unit_price"):
            continue
        last = link.last_sale(
            ctx.db,
            customer_id=customer,
            item_id=_uuid(row.get("item_id", "")),
            description=row.get("description", ""),
        )
        if last is None:
            notes.append(f"Line {n + 1}: no earlier price found; enter one.")
            continue
        row["unit_price"] = f"{last.unit_price:.2f}"
        filled.append(f"lines.{n}.unit_price")
        for key, value in (("account_id", str(last.account_id)), ("vat_code", last.vat_code)):
            if not row.get(key):
                row[key] = value
                filled.append(f"lines.{n}.{key}")
        if not last.to_this_customer:
            notes.append(f"Line {n + 1}: priced as last invoiced to another customer.")
    set_rows(values, "lines", found)
    return filled, notes


def _apply_invoice(
    db: Session, actor: Actor, values: dict[str, str], resolve: Resolve
) -> tuple[str | None, str | None]:
    invoice_id = link.save_invoice(db, actor, values, rows(values, "lines"))
    return str(invoice_id), f"/finance/sales/{invoice_id}"


CUSTOMER_INVOICE = draft_kind(
    DraftKind(
        tool="draft_customer_invoice",
        noun="Customer invoice",
        fields=(
            FormField(
                "customer_id",
                "Customer",
                "select",
                required=True,
                choices=customer_choices,
                description="Customer name",
            ),
            FormField("doc_date", "Invoice date", "date", required=True, description="YYYY-MM-DD"),
            FormField("due_date", "Due date", "date", description="YYYY-MM-DD; empty for terms"),
            FormField("reference", "Customer's PO number"),
            FormField("memo", "Memo"),
            FormField("lines", "Lines", "lines", required=True, columns=INVOICE_LINES),
        ),
        title=lambda v: "Customer invoice",
        apply=_apply_invoice,
        prepare=_prepare_invoice,
        check=_price_lines,
        icon="file-text",
    ),
    description=(
        "Draft a customer invoice. Leave a line's price empty unless the person gave one: "
        "the last price is filled in and marked for them to check. Confirming saves a draft "
        "invoice; it's issued from the invoice page."
    ),
    permission="finance.sales.create",
    data_kind="business_records",
    area="Customer invoices",
)


# ------------------------------------------------------------------ expense claim

CLAIM_LINES = (
    FormField("day", "Date", "date", description="YYYY-MM-DD"),
    FormField(
        "category_id",
        "Category",
        "select",
        choices=expenses.category_choices,
        description="Expense category name",
    ),
    FormField("description", "Description"),
    FormField("amount", "Amount", "number"),
    FormField(
        "receipt",
        "Receipt",
        "attachment",
        description="The attached file that is this line's receipt, by its name",
    ),
    FormField("no_receipt_reason", "No receipt because"),
)


def _check_claim(ctx: Context, values: dict[str, str]) -> tuple[list[str], list[str]]:
    """Receipt names become the task's files; lines that look claimed already are flagged."""
    from app.modules.agents.models import AgentTask  # noqa: PLC0415

    task = ctx.db.get(AgentTask, ctx.task_id) if ctx.task_id else None
    attached = [a for a in (task.attachments if task else []) if not a.get("removed")]
    found = rows(values, "lines")
    notes: list[str] = []
    for n, row in enumerate(found, start=1):
        name = row.get("receipt", "")
        if name and not name.startswith("file:"):
            same = [a for a in attached if a["name"].lower() == name.lower()]
            row["receipt"] = f"file:{same[0]['id']}" if len(same) == 1 else ""
            if not same:
                notes.append(f"Line {n}: couldn't find the attached file “{name}”.")
        file_id = _uuid(row.get("receipt", "")[5:])
        sha = files.sha256_of(ctx.db, file_id) if file_id else None
        for flag in expenses.possible_duplicates(
            ctx.db, ctx.asker, _when(row.get("day", "")), _amount(row.get("amount", "")), sha
        ):
            notes.append(f"Line {n}: possible duplicate. {flag}")
    set_rows(values, "lines", found)
    return [], notes


def _apply_claim(
    db: Session, actor: Actor, values: dict[str, str], resolve: Resolve
) -> tuple[str | None, str | None]:
    found = rows(values, "lines")
    if not found:
        raise ValidationFailed(field_errors={"lines": "Add at least one line."})
    claim_id = expenses.draft_claim(db, actor, values.get("title", "") or "Expenses")
    for n, row in enumerate(found, start=1):
        errors: dict[str, str] = {}
        day = _when(row.get("day", ""))
        if day is None:
            errors["lines"] = f"Line {n}: enter the date."
            raise ValidationFailed(field_errors=errors)
        try:
            line_id = expenses.save_line(
                db,
                actor,
                claim_id,
                None,
                day=day,
                category_id=_uuid(row.get("category_id", "")),
                description=row.get("description", ""),
                cost_centre_id=None,
                amount=row.get("amount", ""),
                no_receipt_reason=row.get("no_receipt_reason", ""),
                project_id="",
                vehicle_id="",
            )
        except ValidationFailed as exc:
            problem = "; ".join((exc.field_errors or {}).values()) or "check it."
            raise ValidationFailed(field_errors={"lines": f"Line {n}: {problem}"}) from None
        if row.get("receipt"):
            expenses.link_receipt(db, actor, line_id, resolve(row["receipt"]))
    return str(claim_id), f"/expenses/{claim_id}"


EXPENSE_CLAIM = draft_kind(
    DraftKind(
        tool="draft_expense_claim",
        noun="Expense claim",
        fields=(
            FormField(
                "title",
                "Claim title",
                description="What the claim is for, e.g. 'Lagos client visit'; used if a new "
                "claim is started",
            ),
            FormField("lines", "Expenses", "lines", required=True, columns=CLAIM_LINES),
        ),
        title=lambda v: f"Expense claim: {v.get('title') or 'expenses'}",
        apply=_apply_claim,
        prepare=lambda db, v: resolve_rows(
            db, v, "lines", {"category_id": (expenses.category_choices, "category")}
        ),
        check=_check_claim,
        icon="wallet",
    ),
    description=(
        "Draft the person's own expense lines, one per receipt (from attached receipts or "
        "what they said). Confirming adds them to their draft claim (or starts one); they "
        "submit it themselves."
    ),
    permission="expenses.claim.create",
    data_kind="business_records",
    area="Expense claims",
)
