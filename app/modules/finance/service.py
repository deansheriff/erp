"""What other modules may use from finance (ADR 0023): hand over a balanced journal in the
same transaction as the document behind it, see how those journals stand, and pick
accounts. Inventory posts its own documents' journals through `post_document_journal`
(source `stock`, ADR 0028). Procurement drafts purchase orders and reads suppliers' order
history through `procurement_link` (ADR 0030)."""

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.identity.schemas import Actor
from app.modules.finance import agents_link as agents
from app.modules.finance import checks_link as checks
from app.modules.finance import credit, periods
from app.modules.finance import forecast_link as forecasts
from app.modules.finance.accounts import all_accounts, postable
from app.modules.finance.customers import CustomerMatch
from app.modules.finance.customers import choices as customer_choices
from app.modules.finance.customers import find as find_customer
from app.modules.finance.customers import find_by_phone as find_customer_by_phone
from app.modules.finance.customers import lookup as lookup_customer
from app.modules.finance.customers import quick_add as quick_add_customer
from app.modules.finance.customers import search as search_customers
from app.modules.finance.customers import with_email as customers_with_email
from app.modules.finance.customers import with_phone as customers_with_phone
from app.modules.finance.journals import (
    SystemLine,
    post_document_journal,
    post_system_journal,
    statuses,
)
from app.modules.finance.models import VAT_CODES, Account, BankAccount
from app.modules.finance.procurement_link import (
    OrderFacts,
    OrderLineDraft,
    SupplierInfo,
    all_suppliers,
    draft_order,
    order_status,
    orders_by_supplier,
    purchase_accounts,
    supplier_choices,
    supplier_history,
    suppliers_by_id,
)
from app.modules.finance.project_link import (
    ProjectLink,
    ProjectPosting,
    ProjectTotal,
    customer_email,
    customer_names,
    project_postings,
    project_totals,
)
from app.modules.finance.project_link import check as check_project
from app.modules.finance.project_link import link as project_link
from app.modules.finance.project_link import set_link as set_project_link
from app.modules.finance.sales import VAT_LABELS, InvoiceBrief, customer_invoices, organisation_name
from app.modules.finance.stock_link import Source as StockSource
from app.modules.finance.stock_link import StockItem, StockLine, link, set_link
from app.modules.finance.tax import vat_amount, vat_rate_on
from app.modules.finance.vehicle_link import VehicleCost, VehicleLink, vehicle_costs
from app.modules.finance.vehicle_link import check as check_vehicle
from app.modules.finance.vehicle_link import link as vehicle_link
from app.modules.finance.vehicle_link import set_link as set_vehicle_link

__all__ = [
    "VAT_CODES",
    "VAT_LABELS",
    "Account",
    "CustomerMatch",
    "InvoiceBrief",
    "OrderFacts",
    "OrderLineDraft",
    "ProjectLink",
    "ProjectPosting",
    "ProjectTotal",
    "StockItem",
    "StockLine",
    "StockSource",
    "SupplierInfo",
    "SystemLine",
    "TransferAccount",
    "VehicleCost",
    "VehicleLink",
    "agents",
    "all_accounts",
    "all_suppliers",
    "check_project",
    "check_vehicle",
    "checks",
    "credit",
    "customer_choices",
    "customer_email",
    "customer_invoices",
    "customer_names",
    "customers_with_email",
    "customers_with_phone",
    "draft_order",
    "find_customer",
    "find_customer_by_phone",
    "forecasts",
    "link",
    "lookup_customer",
    "order_status",
    "orders_by_supplier",
    "organisation_name",
    "post_document_journal",
    "post_system_journal",
    "postable",
    "project_link",
    "project_postings",
    "project_totals",
    "purchase_accounts",
    "quick_add_customer",
    "search_customers",
    "set_link",
    "set_project_link",
    "set_vehicle_link",
    "statuses",
    "supplier_choices",
    "supplier_history",
    "suppliers_by_id",
    "transfer_account",
    "transfer_accounts",
    "vat_amount",
    "vat_output_code",
    "vat_rate_on",
    "vehicle_costs",
    "vehicle_link",
]


def vat_output_code(db: Session) -> str:
    """The VAT output account's code, for journals other modules hand over (ADR 0037)."""
    return periods.settings(db).vat_output_code


@dataclass(frozen=True, slots=True)
class TransferAccount:
    """A bank account customers can pay into by transfer (the chat bot, ADR 0038)."""

    id: uuid.UUID
    bank_name: str
    account_number: str
    account_name: str

    @property
    def label(self) -> str:
        return f"{self.account_name} · {self.bank_name} · {self.account_number}"


def transfer_accounts(db: Session) -> list[TransferAccount]:
    """Active bank accounts with a bank, number and name, for customers to pay into."""
    rows = db.scalars(
        select(BankAccount)
        .where(
            BankAccount.is_active,
            BankAccount.bank_name.is_not(None),
            BankAccount.account_number.is_not(None),
            BankAccount.account_name.is_not(None),
        )
        .order_by(BankAccount.account_name)
    )
    return [
        TransferAccount(r.id, r.bank_name or "", r.account_number or "", r.account_name or "")
        for r in rows
    ]


def transfer_account(db: Session, account_id: uuid.UUID) -> TransferAccount | None:
    return next((a for a in transfer_accounts(db) if a.id == account_id), None)


def customer_rows(db: Session, actor: Actor, q: str, today: date) -> list[Any]:
    """Customers with their balance and overdue amount, as the person may see them (ADR
    0041: an agent's lookup). Checks `finance.customer.read`."""
    from app.modules.finance import customers  # noqa: PLC0415

    return customers.list_customers(db, actor, q=q, today=today)[:50]


def supplier_rows(db: Session, actor: Actor, q: str, today: date) -> list[Any]:
    """Suppliers with their balance and overdue amount (bank accounts masked). Checks
    `finance.supplier.read`."""
    from app.modules.finance import suppliers  # noqa: PLC0415

    return suppliers.list_suppliers(db, actor, q=q, today=today)[:50]
