"""Till receipts (ADR 0037): what a receipt says, printed from the browser at 80 or 58 mm,
as a narrow PDF, emailed, or texted through the SMS outbox (15c)."""

import io
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ValidationFailed
from app.identity.schemas import Actor
from app.mail import service as mail
from app.modules.pos import common, selling
from app.org import service as org
from app.sms import service as sms

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass(frozen=True, slots=True)
class ReceiptLine:
    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal


@dataclass
class Receipt:
    sale_id: uuid.UUID
    business: str
    address: str | None
    tin: str | None
    branch: str
    till: str
    cashier: str
    number: str
    sold_at: datetime
    width: int
    customer: str | None
    lines: list[ReceiptLine] = field(default_factory=list)
    total: Decimal = common.ZERO
    vat: Decimal = common.ZERO
    vat_rates: list[Decimal] = field(default_factory=list)
    payments: list[tuple[str, Decimal, str | None]] = field(default_factory=list)
    change: Decimal = common.ZERO
    footer: str | None = None
    customer_email: str | None = None
    customer_phone: str | None = None
    discount: Decimal = common.ZERO
    points_redeemed: int = 0
    points_earned: int = 0

    @property
    def local_time(self) -> datetime:
        return self.sold_at.astimezone(ZoneInfo(get_settings().timezone))

    @property
    def vat_label(self) -> str:
        rates = sorted({r.normalize() for r in self.vat_rates if r})
        return "VAT " + ", ".join(f"{r:f}%" for r in rates) + " included" if rates else "No VAT"


def receipt(db: Session, actor: Actor, sale_id: uuid.UUID) -> Receipt:
    view = selling.sale_view(db, actor, sale_id)
    organisation = org.get_organization(db)
    return Receipt(
        sale_id=view.sale.id,
        business=organisation.display_name if organisation else "Kxmeleon",
        address=organisation.address if organisation else None,
        tin=organisation.tin if organisation else None,
        branch=view.branch,
        till=view.register.code,
        cashier=view.cashier,
        number=view.sale.number,
        sold_at=view.sale.sold_at,
        width=view.register.receipt_width,
        customer=view.customer.name if view.customer else None,
        lines=[ReceiptLine(x.description, x.quantity, x.unit_price, x.amount) for x in view.lines],
        total=view.sale.total,
        vat=view.sale.vat,
        vat_rates=[x.vat_rate for x in view.lines],
        payments=[(name, p.amount, p.reference) for name, p in view.payments],
        change=view.sale.change_given,
        footer=common.settings(db).receipt_footer,
        customer_email=view.customer.email if view.customer else None,
        customer_phone=view.customer.phone if view.customer else None,
        discount=view.sale.discount,
        points_redeemed=view.sale.points_redeemed,
        points_earned=view.sale.points_earned,
    )


def _amount(value: Decimal) -> str:
    return f"{value:,.2f}"


def _quantity(value: Decimal) -> str:
    return f"{value.normalize():f}"


def pdf(db: Session, actor: Actor, sale_id: uuid.UUID) -> tuple[str, bytes]:  # noqa: PLR0915  (one strip, top to bottom)
    """(filename, PDF) of a receipt on a strip as wide as the till's paper. reportlab's
    built-in fonts have no naira sign, so amounts are plain figures as on the printout."""
    r = receipt(db, actor, sale_id)
    width = r.width * mm
    left, right = 4 * mm, width - 4 * mm
    rows = 14 + len(r.lines) * 2 + len(r.payments) + (3 if r.footer else 0)
    height = max(rows * 4.6 * mm + 20 * mm, 80 * mm)
    buffer = io.BytesIO()
    c = Canvas(buffer, pagesize=(width, height))
    c.setTitle(f"Receipt {r.number}")
    y = height - 8 * mm
    small = 7 if r.width == 58 else 8

    def text(value: str, *, at: str = "left", bold: bool = False, size: float = small) -> None:
        nonlocal y
        c.setFont("Courier-Bold" if bold else "Courier", size)
        if at == "centre":
            c.drawCentredString(width / 2, y, value)
        elif at == "right":
            c.drawRightString(right, y, value)
        else:
            c.drawString(left, y, value)

    def pair(label: str, value: str, *, bold: bool = False) -> None:
        nonlocal y
        text(label, bold=bold)
        text(value, at="right", bold=bold)
        y -= 4.2 * mm

    def rule() -> None:
        nonlocal y
        c.setDash(1, 2)
        c.line(left, y + 1.5 * mm, right, y + 1.5 * mm)
        c.setDash()
        y -= 3 * mm

    text(r.business.upper(), at="centre", bold=True, size=small + 1)
    y -= 4.6 * mm
    for value in filter(None, [r.address, f"TIN {r.tin}" if r.tin else None]):
        text(value[:48], at="centre")
        y -= 4.2 * mm
    y -= 1.5 * mm
    pair(f"{r.branch} · {r.till}", "")
    pair(f"Cashier: {r.cashier}", "")
    pair(r.number, f"{r.local_time:%d %b %Y %H:%M}")
    if r.customer:
        pair(f"Customer: {r.customer}", "")
    rule()
    for line in r.lines:
        text(line.description[:40])
        y -= 4.2 * mm
        pair(f"{_quantity(line.quantity)} x {_amount(line.unit_price)}", _amount(line.amount))
    rule()
    if r.discount:
        pair("Discounts", f"({_amount(r.discount)})")
    pair("TOTAL", _amount(r.total), bold=True)
    pair(r.vat_label, _amount(r.vat))
    for name, amount, reference in r.payments:
        pair(f"{name}{' ref ' + reference if reference else ''}"[:34], _amount(amount))
    if r.change:
        pair("Change", _amount(r.change), bold=True)
    if r.footer:
        rule()
        for chunk in _wrap(r.footer, 40 if r.width == 80 else 30):
            text(chunk, at="centre")
            y -= 4.2 * mm
    c.showPage()
    c.save()
    return f"{r.number}.pdf", buffer.getvalue()


def _wrap(value: str, width: int) -> list[str]:
    out, line = [], ""
    for word in value.split():
        if line and len(line) + 1 + len(word) > width:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return [*out, line] if line else out


def email(db: Session, actor: Actor, sale_id: uuid.UUID, *, to: str) -> str:
    """Email a receipt; the mail outbox sends it. Returns the address."""
    address = to.strip().lower()
    if not EMAIL.match(address):
        raise ValidationFailed(
            field_errors={"email": "Enter an email address, like amaka@example.com."}
        )
    r = receipt(db, actor, sale_id)
    mail.queue(
        db,
        to=address,
        template="pos_receipt",
        context={
            "organisation": r.business,
            "number": r.number,
            "when": f"{r.local_time:%d %b %Y, %H:%M}",
            "branch": r.branch,
            "lines": [
                {
                    "description": x.description,
                    "quantity": _quantity(x.quantity),
                    "amount": f"₦{_amount(x.amount)}",
                }
                for x in r.lines
            ],
            "total": f"₦{_amount(r.total)}",
            "vat_label": r.vat_label,
            "vat": f"₦{_amount(r.vat)}",
            "payments": [
                {"name": name, "amount": f"₦{_amount(amount)}"} for name, amount, _ in r.payments
            ],
            "change": f"₦{_amount(r.change)}" if r.change else "",
            "footer": r.footer or "",
        },
    )
    common.audit(db, actor, "receipt.email", "pos_sale", sale_id, to=address)
    return address


def text(db: Session, actor: Actor, sale_id: uuid.UUID, *, to: str) -> str:
    """Text a short receipt (no link) through the SMS outbox. Returns the number."""
    r = receipt(db, actor, sale_id)
    body = (
        f"{r.business}: receipt {r.number}, NGN {_amount(r.total)}, "
        f"{r.local_time:%d %b %Y %H:%M}. Thank you."
    )
    row = sms.queue(db, to=to, body=body, purpose="pos_receipt", reference=r.number)
    common.audit(db, actor, "receipt.text", "pos_sale", sale_id, to=row.to_number[:7] + "…")
    return row.to_number
