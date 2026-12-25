"""Customer conversations, 19d (ADR 0042): a WhatsApp number that one customer has links by
itself; anywhere else staff confirm; a person's link holds for all the contact's chats and
one they removed stays removed; everyone in the chat sees orders from every branch, and
only people who read sales in Finance see invoices."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from tests.conversations.conftest import Desk
from tests.pos.conftest import Counter, counter  # noqa: F401
from tests.pos.test_pos_selling import _open, _sale

from app.audit.models import AuditLog
from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.models import User
from app.modules.chatbot.models import ChatbotContact
from app.modules.conversations import customer, sync
from app.modules.conversations.models import ConversationChat
from app.modules.finance import customers, receipts, sales
from app.modules.finance import service as finance
from app.modules.finance.models import Customer
from app.modules.finance.sales import DocumentInput, LineInput
from app.modules.pos.models import Sale

pytestmark = pytest.mark.db

D = Decimal


def _made(desk: Desk, name: str, phone: str = "", email: str = "") -> uuid.UUID:
    made = finance.quick_add_customer(
        desk.db, desk.actor("Chi"), name=name, phone=phone, email=email
    )
    return made.id


def _copy(desk: Desk) -> dict[int, uuid.UUID]:
    sync.sync_all(desk.db)
    return {c.chatwoot_id: c.id for c in desk.db.scalars(select(ConversationChat))}


def _why(panel: customer.Panel) -> list[tuple[str, str]]:
    return [(c.name, c.why) for c in panel.suggestions]


@pytest.mark.parametrize(
    ("typed", "key"),
    [
        ("0803 111 2222", "2348031112222"),
        ("+234 (0) 803-111-2222", "2348031112222"),
        ("8031112222", "2348031112222"),
        ("002348031112222", "2348031112222"),
        ("+1 803 111 2222", "18031112222"),  # not the Nigerian number it ends like
        ("111 2222", ""),
        ("", ""),
    ],
)
def test_one_way_to_write_a_number(typed: str, key: str) -> None:
    assert customers.phone_key(typed) == key


def test_a_whatsapp_number_links_by_itself(desk: Desk) -> None:
    desk.show(4)
    desk.account.chat(801, 4, "Tunde B")
    desk.account.chat(802, 4, "American", phone="+18031112222")
    chat = _copy(desk)
    dayo = desk.actor("Dayo")
    assert customer.panel(desk.db, dayo, chat[801]).linked is None
    tunde = _made(desk, "Tunde Bakare", "0701 000 0000 / 0803 111 2222")
    linked = customer.panel(desk.db, dayo, chat[801]).linked
    assert linked is not None
    assert (linked.name, linked.how) == ("Tunde Bakare", "Linked by WhatsApp number")
    # A foreign number with the same last ten digits is someone else.
    other = customer.panel(desk.db, dayo, chat[802])
    assert other.linked is None and other.suggestions == []
    # Two customers now have the number: staff choose.
    _made(desk, "Bakare Stores", "08031112222")
    panel = customer.panel(desk.db, dayo, chat[801])
    assert panel.linked is None and "More than one customer" in panel.caution
    assert _why(panel) == [
        ("Bakare Stores", "Same phone number"),
        ("Tunde Bakare", "Same phone number"),
    ]
    # An inactive customer doesn't count.
    row = desk.db.get(Customer, tunde)
    assert row is not None
    row.is_active = False
    desk.db.flush()
    linked = customer.panel(desk.db, dayo, chat[801]).linked
    assert linked is not None and linked.name == "Bakare Stores"


def test_elsewhere_staff_confirm_and_the_link_is_the_contacts(desk: Desk) -> None:
    db, a = desk.db, desk.account
    desk.show(4)
    desk.show(5, desk.lekki)
    a.chat(811, 5, "Ngozi Eze", contact=77)
    a.conversations[811]["meta"]["sender"]["email"] = "Ngozi@example.com"
    a.chat(812, 4, "Ngozi", contact=77, phone="+2349090000000")
    chat = _copy(desk)
    dayo, efe = desk.actor("Dayo"), desk.actor("Efe")
    ngozi = _made(desk, "Ngozi Eze", email="ngozi@example.com")
    stores = _made(desk, "N. Eze Stores", "08031112222")
    panel = customer.panel(db, dayo, chat[811])
    assert panel.linked is None
    assert panel.caution == "These details may not be their own. Check before linking."
    assert _why(panel) == [("N. Eze Stores", "Same phone number"), ("Ngozi Eze", "Same email")]
    # Only someone who sees the chat may link it.
    with pytest.raises(NotFound):
        customer.link(db, efe, chat[811], ngozi)
    customer.link(db, dayo, chat[811], ngozi)
    for number in (811, 812):  # both of the contact's chats
        linked = customer.panel(db, dayo, chat[number]).linked
        assert linked is not None and linked.name == "Ngozi Eze"
        assert linked.how.startswith("Linked by ") and "WhatsApp" not in linked.how
    customer.link(db, dayo, chat[811], stores)
    linked = customer.panel(db, dayo, chat[811]).linked
    assert linked is not None and linked.name == "N. Eze Stores"
    customer.remove_link(db, dayo, chat[811])
    assert customer.panel(db, dayo, chat[811]).linked is None
    row = db.get(Customer, ngozi)
    row.is_active = False
    db.flush()
    with pytest.raises(Conflict):
        customer.link(db, dayo, chat[811], ngozi)
    done = db.scalars(
        select(AuditLog)
        .where(AuditLog.action.like("conversations.customer_%"))
        .order_by(AuditLog.id)
    ).all()
    assert sorted(e.action.rsplit("_", 1)[1] for e in done) == ["link", "link", "unlink"]


def test_a_removed_link_stays_removed(desk: Desk) -> None:
    desk.show(4)
    desk.account.chat(821, 4, "Tunde Bakare")
    chat, dayo = _copy(desk)[821], desk.actor("Dayo")
    tunde = _made(desk, "Tunde Bakare", "08031112222")
    assert customer.panel(desk.db, dayo, chat).linked is not None
    customer.remove_link(desk.db, dayo, chat)
    panel = customer.panel(desk.db, dayo, chat)
    assert panel.linked is None and _why(panel) == [("Tunde Bakare", "Same phone number")]
    customer.remove_link(desk.db, dayo, chat)  # again: nothing to do
    customer.link(desk.db, dayo, chat, tunde)
    assert customer.panel(desk.db, dayo, chat).linked is not None


def test_searching_and_adding(desk: Desk) -> None:
    db = desk.db
    desk.show(4)
    desk.account.chat(831, 4, "Amaka Obi")
    chat, dayo = _copy(desk)[831], desk.actor("Dayo")
    _made(desk, "Okafor Foods", "0802 555 6666")
    _made(desk, "Okafor Email", email="okafor@example.com")
    found = customer.search(db, dayo, chat, "okafor")
    assert [(c.name, c.why) for c in found] == [
        ("Okafor Email", "ok•••@example.com"),
        ("Okafor Foods", "080 ••• 6666"),
    ]
    with pytest.raises(ValidationFailed) as exc:
        customer.add(db, dayo, chat, name="okafor foods", phone="", email="")
    assert "customer_name" in (exc.value.field_errors or {})
    # Left empty, the phone is the chat's own.
    customer.add(db, dayo, chat, name="Amaka Obi", phone="", email="")
    row = db.scalars(select(Customer).where(Customer.name == "Amaka Obi")).one()
    assert row.phone == "+2348031112222"
    linked = customer.panel(db, dayo, chat).linked
    assert linked is not None and linked.code == row.code
    with pytest.raises(PermissionDenied):
        customer.search(db, desk.actor("Hauwa"), chat, "okafor")


def test_orders_for_everyone_invoices_for_finance(
    desk: Desk,
    counter: Counter,  # noqa: F811
) -> None:
    db = desk.db
    desk.show(4)
    desk.account.chat(841, 4, "Tunde Bakare", contact=88)
    chat = _copy(desk)[841]
    tunde = _made(desk, "Tunde Bakare", "08031112222")
    other = _made(desk, "Somebody Else", "08099999999")
    _open(counter)
    paid = [("cash", "200", "")]
    sold = [
        _sale(counter, [(counter.packaging, "1")], paid, customer=str(c)).sale_id
        for c in (tunde, tunde, other)
    ]
    first, second = (db.get(Sale, s) for s in sold[:2])
    first.sold_at = clock.now() - timedelta(days=1)
    first.branch_id, first.status = desk.wuse, "refunded"  # bought at another branch
    db.flush()

    bola, today = counter.actor("Bola"), clock.today()

    def invoice(price: str, due_in: int) -> uuid.UUID:
        line = LineInput("Rice", str(desk.shop.account("4100").id), "", "1", price, "zero")
        due = today + timedelta(days=due_in)
        data = DocumentInput("invoice", str(tunde), today, due, None, "", "", "", [line])
        made = sales.save_draft(db, bola, None, data)
        sales.issue(db, bola, made)
        return made

    settled, late, _ = invoice("65000", 5), invoice("120000", 0), invoice("1000", 10)
    db.get(sales.SalesDocument, late).due_date = today - timedelta(days=3)
    bank = str(desk.shop.account("1010").id)
    receipts.record(
        db,
        bola,
        receipts.ReceiptInput(
            str(tunde), today, bank, "TRF-1", "65000", "", "", [(str(settled), "65000")]
        ),
    )
    db.add(
        ChatbotContact(
            contact_id=88,
            preferred_language="en",
            preferences="Prefers delivery after 6pm",
            summaries=[
                {"date": "2025-12-11", "summary": "Asked the price."},
                {"date": "2025-12-12", "summary": "Asked about the cooker."},
            ],
        )
    )
    db.flush()

    # Dayo works at Lekki: every branch's orders, and no invoices.
    seen = customer.panel(db, desk.actor("Dayo"), chat)
    assert [(o.number, o.status) for o in seen.orders] == [
        (second.number, "Paid"),
        (first.number, "Refunded"),
    ]
    assert seen.orders[0].detail.endswith("· Lagos Lekki")
    assert seen.orders[1].detail.endswith("· Abuja Wuse")
    assert seen.invoices is None and seen.owes == 0
    assert seen.memory is not None
    assert seen.memory.facts == ["Speaks English", "Prefers delivery after 6pm"]
    assert seen.memory.chats == [
        "12 Dec 2025: Asked about the cooker.",
        "11 Dec 2025: Asked the price.",
    ]
    # An auditor reads chats and sales, and changes nothing.
    hauwa = db.get(User, desk.shop.hr.org.users["Hauwa"])
    desk.shop.hr.people.give(hauwa, "auditor")
    seen = customer.panel(db, desk.actor("Hauwa"), chat)
    assert seen.may_link is False and seen.owes == D("121000.00")
    assert [(i.total, i.status) for i in seen.invoices or []] == [
        (D("120000.00"), "Overdue"),
        (D("1000.00"), "Unpaid"),
        (D("65000.00"), "Paid"),
    ]
    with pytest.raises(PermissionDenied):
        customer.remove_link(db, desk.actor("Hauwa"), chat)
