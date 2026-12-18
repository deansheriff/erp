"""Writing replies (ADR 0041, 18f): the agent looks at the customer's account and writes a
reply to a pasted email for the person to copy (nothing is sent). It's signed as the
person, lists the figures it quoted with links to check them, and is posted in Chat with
a card. Supplier accounts never show bank details; writing a reply needs no record
permission on the agent's role."""

from datetime import date

import pytest
from sqlalchemy import select

from app.core import clock
from app.modules.agents import run, tools, work
from app.modules.agents.models import Agent, AgentReply
from app.modules.agents.tools import Context
from app.modules.agents.tools.replies import signature
from app.modules.assistant.models import KINDS
from app.modules.finance import customers
from tests.agents.conftest import Ag, looks, says
from tests.agents.test_chat import _chat_for, _open, _said
from tests.agents.test_finance_drafts import _past_invoice
from tests.finance.conftest import Finance, finance  # noqa: F401
from tests.finance.test_payables import _supplier

pytestmark = pytest.mark.db

EMAIL = """From: accounts@ikoyidental.example
Hi, we haven't received invoice INV-00231. Can you resend it and confirm what we owe?
Thanks, Bisi"""


def _offered(ag: Ag) -> set[str]:
    agent = ag.db.get(Agent, ag.agent_id)
    assert agent is not None
    return {
        t.name
        for t in tools.offered(
            ag.db,
            asker_id=ag.hr.org.users["Chi"],
            agent_user_id=agent.user_id,
            kinds=frozenset(KINDS),
        )
    }


def test_writing_needs_only_the_persons_permission(ag: Ag) -> None:
    # The agent's role is lookups only; Chi may give tasks and read customers.
    names = _offered(ag)
    assert {"write_reply", "customer_account"} <= names
    assert "supplier_account" not in names  # Chi can't read suppliers


def test_a_reply_to_a_customer_is_signed_listed_and_posted_in_chat(
    ag: Ag,
    finance: Finance,  # noqa: F811
) -> None:
    _chat_for(ag, "Chi")
    cid = _open(ag)
    clinic = customers.quick_add(
        ag.db, ag.actor("Ada"), name="Ikoyi Dental Clinic", phone="0802 000 1111", email=""
    )
    _past_invoice(finance, clinic.id, "118250", date(2026, 10, 16))
    ag.brain.turns = [
        looks("customer_account", name="Ikoyi Dental"),
        looks(
            "write_reply",
            to="Bisi at Ikoyi Dental Clinic",
            language="English",
            body="Dear Bisi,\n\nThank you for your message. The balance is ₦118,250.00.\n\n"
            "Kind regards,",
            figures=[
                {
                    "label": "Balance",
                    "value": "₦118,250.00",
                    "link": f"/finance/customers/{clinic.id}",
                },
                {"label": "Elsewhere", "value": "₦1.00", "link": "https://evil.example/x"},
            ],
            note="Attach INV-00231 in your email.",
        ),
        says("Here's a reply. Check the figures before you copy it."),
    ]
    task_id = work.give(ag.db, ag.actor("Chi"), ag.agent_id, f"Reply to this:\n{EMAIL}")
    run.settle(ag.db, task_id)

    lines = [e.text for e in work.get(ag.db, ag.actor("Chi"), task_id).events]
    assert "Looked at Ikoyi Dental's account" in lines
    [reply] = work.get(ag.db, ag.actor("Chi"), task_id).replies
    sign = signature(Context(ag.db, ag.actor("Chi"), clock.today(), frozenset(KINDS), task_id))
    assert reply.body.endswith(f"Kind regards,\n\n{sign}")
    assert sign.startswith(ag.actor("Chi").full_name)
    assert reply.figures == [
        {"label": "Balance", "value": "₦118,250.00", "link": f"/finance/customers/{clinic.id}"},
        {"label": "Elsewhere", "value": "₦1.00", "link": ""},  # never a link outside the app
    ]
    assert reply.note == "Attach INV-00231 in your email." and reply.language == "English"

    posted = _said(ag, cid)
    assert [m.body for m in posted][:2] == [
        reply.body,
        "Here's a reply. Check the figures before you copy it.",
    ]
    card = posted[0].card or {}
    assert card["title"] == "Reply to Bisi at Ikoyi Dental Clinic"
    assert "• Balance: ₦118,250.00" in card["text"]
    assert [link["href"] for link in card["links"]] == [
        f"/finance/customers/{clinic.id}",
        f"/agents/tasks/{task_id}",
    ]
    assert reply.posted_at is not None
    # Posted once: a later answer on the task doesn't post it again.
    assert ag.db.scalars(select(AgentReply)).one().posted_at == reply.posted_at


def test_the_accounts_show_what_a_reply_needs(ag: Ag, finance: Finance) -> None:  # noqa: F811
    from app.modules.finance import service as fin

    clinic = customers.quick_add(
        ag.db, ag.actor("Ada"), name="Ikoyi Dental Clinic", phone="0802 000 1111", email=""
    )
    _past_invoice(finance, clinic.id, "118250", date(2026, 10, 16))
    account = fin.agents.customer_account(
        ag.db, ag.actor("Ada"), clinic.id, today=date(2026, 12, 1)
    )
    invoices: list[dict[str, str]] = account["open_invoices"]  # type: ignore[assignment]
    [invoice] = invoices
    assert account["balance"] == "118250.00" and invoice["balance"] == "118250.00"
    assert invoice["link"].startswith("/finance/sales/")

    supplier_id = _supplier(finance, bank=True)
    account = fin.agents.supplier_account(ag.db, ag.actor("Ada"), supplier_id, today=clock.today())
    assert account["name"] == "Lagos Office Supplies Ltd"
    assert "0123454821" not in str(account) and "GTBank" not in str(account)
