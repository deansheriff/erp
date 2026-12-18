"""Finance drafts (ADR 0041, 18e): a supplier not on file is drafted with its bill (bank
details left for the person); a bill naming a purchase order takes the order's lines and
notes what differs; an invoice line without a price gets the last price, marked
Suggested; expense lines go on the person's own draft claim with their receipts, and a
receipt or amount claimed already is flagged. Line items are corrected cell by cell."""

import json
import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.errors import Conflict, ValidationFailed
from app.files.models import StoredFile
from app.modules.agents import run, setup, tools, work
from app.modules.agents.models import Agent, AgentDraft, AgentTask
from app.modules.agents.setup import AgentInput
from app.modules.expenses.models import ExpenseDocument, ExpenseLine
from app.modules.finance import customers, purchasing
from app.modules.finance.models import (
    Bill,
    BillLine,
    SalesDocument,
    SalesLine,
    Supplier,
)
from tests.agents.conftest import Ag, looks, make_role, says
from tests.agents.test_files import _clean, _give
from tests.files.conftest import png
from tests.finance.conftest import Finance, finance  # noqa: F401
from tests.finance.test_payables import _po, _supplier

pytestmark = pytest.mark.db

FINANCE_AGENT = {
    "finance.supplier.read": "organization",
    "finance.supplier.manage": "organization",
    "finance.purchase.read": "organization",
    "finance.purchase.create": "organization",
    "finance.sales.read": "organization",
    "finance.sales.create": "organization",
    "finance.customer.read": "organization",
    "expenses.claim.create": "self",
    "expenses.claim.read": "self",
}


@pytest.fixture()
def fin(ag: Ag, finance: Finance) -> Ag:  # noqa: F811
    role = make_role(ag.db, "Finance drafts", FINANCE_AGENT)
    setup.save(
        ag.db,
        ag.actor("Ada"),
        ag.agent_id,
        AgentInput("Femi", "Finance agent", "", str(role.id), True),
    )
    return ag


def _run(ag: Ag, request: str) -> AgentTask:
    task_id = work.give(ag.db, ag.actor("Chi"), ag.agent_id, request)
    run.settle(ag.db, task_id)
    task = ag.db.get(AgentTask, task_id)
    assert task is not None
    return task


def _rows(draft: AgentDraft) -> list[dict[str, str]]:
    return list(json.loads(draft.values["lines"]))


def test_line_items_are_offered_as_a_table_without_hidden_columns(fin: Ag) -> None:
    agent = fin.db.get(Agent, fin.agent_id)
    assert agent is not None
    offered = {
        t.name: t
        for t in tools.offered(
            fin.db,
            asker_id=fin.hr.org.users["Chi"],
            agent_user_id=agent.user_id,
            kinds=frozenset({"directory", "business_records"}),
        )
    }
    assert {
        "draft_new_supplier",
        "draft_supplier_bill",
        "draft_customer_invoice",
        "draft_expense_claim",
    } <= set(offered)
    supplier = set(offered["draft_new_supplier"].parameters["properties"])
    assert not supplier & {"bank_name", "bank_code", "account_number", "account_name"}
    lines = offered["draft_supplier_bill"].parameters["properties"]["lines"]
    assert lines["type"] == "array"
    assert set(lines["items"]["properties"]) == {
        "description",
        "account_id",
        "quantity",
        "unit_price",
        "vat_code",
    }


def test_a_new_supplier_and_their_bill(fin: Ag, finance: Finance) -> None:  # noqa: F811
    fin.brain.turns = [
        looks(
            "draft_new_supplier",
            name="Ikeja Cleaning Services Ltd",
            kind="Company",
            email="accounts@ikejaclean.example",
            payment_terms_days="14",
        ),
        looks(
            "draft_supplier_bill",
            supplier_id="draft:1",
            supplier_reference="ICS-2026-041",
            bill_date="2026-09-10",
            lines=[
                {
                    "description": "Office cleaning, September",
                    "account_id": "6400",
                    "quantity": "1",
                    "unit_price": "85000",
                    "vat_code": "standard",
                },
                {"description": "", "unit_price": ""},
            ],
            suggested=["lines.0.account_id"],
        ),
        says("I've drafted the supplier and their bill."),
    ]
    task = _run(fin, "Record this cleaning invoice from Ikeja Cleaning")
    supplier_draft, bill_draft = work.drafts_of(fin.db, task.id)
    assert supplier_draft.values["kind"] == "company"
    assert supplier_draft.values["account_number"] == ""
    rows = _rows(bill_draft)
    assert len(rows) == 1  # the empty row was dropped
    assert rows[0]["account_id"] == str(finance.account("6400").id)
    assert bill_draft.suggested == ["lines.0.account_id"]

    # Confirming the bill before its supplier names the draft to confirm first.
    with pytest.raises(Conflict, match="draft 1"):
        work.confirm(fin.db, fin.actor("Chi"), bill_draft.id)
    work.confirm(
        fin.db,
        fin.actor("Chi"),
        supplier_draft.id,
        {
            "bank_name": "GTBank",
            "bank_code": "058",
            "account_number": "0123454821",
            "account_name": "Ikeja Cleaning Services Ltd",
        },
    )
    supplier = fin.db.scalars(
        select(Supplier).where(Supplier.name == "Ikeja Cleaning Services Ltd")
    ).one()
    assert supplier.payment_terms_days == 14 and supplier.account_number == "0123454821"
    assert supplier_draft.values["account_number"] == ""  # blanks are never kept

    # The person corrects a cell: the form sends each cell by name.
    work.confirm(
        fin.db,
        fin.actor("Chi"),
        bill_draft.id,
        {
            "lines.0.description": "Office cleaning, September",
            "lines.0.account_id": rows[0]["account_id"],
            "lines.0.quantity": "1",
            "lines.0.unit_price": "90000",
            "lines.0.vat_code": "standard",
            "lines.1.description": "",
        },
    )
    bill = fin.db.scalars(select(Bill).where(Bill.supplier_reference == "ICS-2026-041")).one()
    assert bill.supplier_id == supplier.id and bill.status == "draft"
    line = fin.db.scalars(select(BillLine).where(BillLine.bill_id == bill.id)).one()
    assert line.unit_price == Decimal("90000.00")
    assert bill_draft.link == f"/finance/bills/{bill.id}"
    assert _rows(bill_draft)[0]["unit_price"] == "90000"


def test_a_bill_from_its_purchase_order_notes_what_differs(fin: Ag, finance: Finance) -> None:  # noqa: F811
    db, a = finance.db, finance.hr.actor
    supplier_id = _supplier(finance)
    order_id = _po(finance, supplier_id, "Ada")
    purchasing.approve_order(db, a("Bola"), order_id)
    line = purchasing.order_lines(db, order_id)[0]
    purchasing.receive(
        db,
        a("Chi"),
        order_id,
        received_on=date(2026, 9, 5),
        delivery_note="DN-1",
        note="",
        quantities={str(line.id): "8"},
    )
    fin.brain.turns = [
        looks(
            "draft_supplier_bill",
            supplier_id="Lagos Office Supplies",
            supplier_reference="LOS-778",
            bill_date="2026-09-12",
            order_id="po-00001",
            lines=[
                {"description": "A4 paper, boxes", "quantity": "10", "unit_price": "10500"},
                {"description": "Delivery", "quantity": "1", "unit_price": "5000"},
            ],
        ),
        says("Drafted from PO-00001."),
    ]
    task = _run(fin, "Bill this invoice")
    (draft,) = work.drafts_of(db, task.id)
    rows = _rows(draft)
    assert rows == [
        {
            "description": "A4 paper, boxes",
            "account_id": str(finance.account("6300").id),
            "quantity": "8",
            "unit_price": "10000.00",
            "vat_code": "standard",
            "order_line_id": str(line.id),
        }
    ]
    assert draft.values["order_id"] == str(order_id)
    assert draft.values["supplier_id"] == str(supplier_id)
    note = draft.note or ""
    assert "the invoice says 10; 8 received" in note
    assert "₦10,500.00" in note and "₦10,000.00" in note
    assert "“Delivery” is on the invoice but not on PO-00001" in note

    work.confirm(db, a("Chi"), draft.id)
    bill = db.scalars(select(Bill).where(Bill.supplier_reference == "LOS-778")).one()
    assert bill.order_id == order_id
    billed = db.scalars(select(BillLine).where(BillLine.bill_id == bill.id)).one()
    assert billed.order_line_id == line.id and billed.quantity == Decimal("8")


def _past_invoice(f: Finance, customer_id: uuid.UUID, price: str, day: date) -> None:
    doc = SalesDocument(
        kind="invoice",
        number=f"INV-{uuid.uuid4().hex[:6]}",
        status="issued",
        customer_id=customer_id,
        doc_date=day,
        due_date=day,
        total=Decimal(price),
    )
    f.db.add(doc)
    f.db.flush()
    f.db.add(
        SalesLine(
            document_id=doc.id,
            position=1,
            description="Toner cartridge",
            account_id=f.account("4100").id,
            quantity=Decimal(1),
            unit_price=Decimal(price),
            net=Decimal(price),
            vat_code="standard",
            vat_rate=Decimal("7.5"),
            vat=Decimal(0),
        )
    )
    f.db.flush()


def test_invoice_prices_are_suggested_from_the_last_sale(fin: Ag, finance: Finance) -> None:  # noqa: F811
    db, a = finance.db, finance.hr.actor
    mine = customers.quick_add(
        db, a("Ada"), name="Ikoyi Dental Clinic", phone="0802 000 1111", email=""
    )
    other = customers.quick_add(db, a("Ada"), name="Yaba Pharmacy", phone="0802 000 2222", email="")
    _past_invoice(finance, other.id, "41000", date(2026, 9, 1))
    _past_invoice(finance, mine.id, "39500", date(2026, 8, 1))
    fin.brain.turns = [
        looks(
            "draft_customer_invoice",
            customer_id="Ikoyi Dental",
            doc_date="2026-09-20",
            lines=[
                {"description": "Toner cartridge", "quantity": "3"},
                {"description": "Printer service", "quantity": "1"},
            ],
        ),
        looks(
            "draft_customer_invoice",
            customer_id="Yaba Pharmacy",
            doc_date="2026-09-20",
            lines=[
                {
                    "description": "Toner cartridge",
                    "quantity": "2",
                    "unit_price": "40000",
                    "account_id": "Sales revenue",
                }
            ],
        ),
        says("Drafted both invoices."),
    ]
    task = _run(fin, "Invoice Ikoyi Dental for 3 toners and a printer service")
    first, second = work.drafts_of(db, task.id)
    rows = _rows(first)
    assert first.values["customer_id"] == str(mine.id)
    assert rows[0]["unit_price"] == "39500.00"  # this customer's last price, not the latest
    assert rows[0]["account_id"] == str(finance.account("4100").id)
    assert "lines.0.unit_price" in first.suggested
    assert "Line 2: no earlier price found" in (first.note or "")
    assert "lines.0.unit_price" not in second.suggested  # the person gave that price

    # The printer service still has no price: it can't be confirmed as it is.
    with pytest.raises(ValidationFailed):
        work.confirm(db, a("Chi"), first.id)
    assert first.status == "pending"
    work.confirm(
        db,
        a("Chi"),
        first.id,
        {
            "lines.1.unit_price": "15000",
            "lines.1.description": "Printer service",
            "lines.1.quantity": "1",
            "lines.1.account_id": str(finance.account("4100").id),
            "lines.0.description": "Toner cartridge",
            "lines.0.quantity": "3",
            "lines.0.unit_price": "39500.00",
            "lines.0.account_id": str(finance.account("4100").id),
            "lines.0.vat_code": "standard",
        },
    )
    invoice = db.get(SalesDocument, uuid.UUID(first.result_id or ""))
    assert invoice is not None and invoice.status == "draft" and invoice.kind == "invoice"
    prices = sorted(
        line.unit_price
        for line in db.scalars(select(SalesLine).where(SalesLine.document_id == invoice.id))
    )
    assert prices == [Decimal("15000.00"), Decimal("39500.00")]


def test_expense_lines_go_on_my_draft_claim_with_receipts(fin: Ag, scanner: object) -> None:
    receipt = png()
    task = _give(fin, "Claim my taxi fares", ("taxi.png", "image/png", receipt))
    _clean(fin, task)
    category = "Travel"
    fin.brain.turns = [
        looks(
            "draft_expense_claim",
            title="Client visits",
            lines=[
                {
                    "day": "2026-09-08",
                    "category_id": category,
                    "description": "Taxi to Ikoyi",
                    "amount": "6500",
                    "receipt": "taxi.png",
                },
                {
                    "day": "2026-09-09",
                    "category_id": category,
                    "description": "Taxi back",
                    "amount": "4000",
                    "no_receipt_reason": "Driver had no receipts",
                },
            ],
        ),
        says("Drafted your claim lines."),
    ]
    run.settle(fin.db, task.id)
    (draft,) = work.drafts_of(fin.db, task.id)
    rows = _rows(draft)
    assert rows[0]["receipt"] == f"file:{task.attachments[0]['id']}"
    assert not draft.note
    work.confirm(fin.db, fin.actor("Chi"), draft.id)
    claim = fin.db.get(ExpenseDocument, uuid.UUID(draft.result_id or ""))
    assert claim is not None and claim.status == "draft" and claim.kind == "claim"
    lines = list(fin.db.scalars(select(ExpenseLine).where(ExpenseLine.document_id == claim.id)))
    assert sorted(line.amount for line in lines) == [Decimal("4000.00"), Decimal("6500.00")]
    taxi = next(line for line in lines if line.amount == Decimal("6500.00"))
    assert str(taxi.receipt_file_id) == task.attachments[0]["id"]

    # The same receipt and the same amount again are flagged, and land on the same claim.
    again = _give(fin, "Claim this", ("taxi-again.png", "image/png", receipt))
    _clean(fin, again)
    fin.brain.turns = [
        looks(
            "draft_expense_claim",
            lines=[
                {
                    "day": "2026-09-09",
                    "category_id": category,
                    "description": "Taxi",
                    "amount": "4000",
                    "receipt": "taxi-again.png",
                }
            ],
        ),
        says("Drafted."),
    ]
    run.settle(fin.db, again.id)
    (second,) = work.drafts_of(fin.db, again.id)
    note = second.note or ""
    assert "Line 1: possible duplicate. The same receipt is already on" in note
    assert "already has ₦4,000.00 on 09 Sep 2026" in note
    work.confirm(fin.db, fin.actor("Chi"), second.id)
    assert second.result_id == str(claim.id)
    assert fin.db.scalars(select(StoredFile)).first() is not None
