"""Writing replies (ADR 0041, 18f): the person pastes an email or message into a task; the
agent looks at the customer's or supplier's account and writes a reply for them to check
and copy. Nothing is sent from here.

Rules agreed for 18f:
- The reply shows on the task with a Copy button (and in Chat, as a card).
- It's signed as the person: their name, job title and the organisation's name (added
  here from their records, never written by the model).
- It may quote figures the person may see (balances, invoice numbers, due dates, order
  status); each is listed under the reply with a link, to check before copying.
- It's written in the language of the message it answers.
"""

import uuid
from typing import Any

from sqlalchemy import func, select

from app.identity.models import User
from app.modules.agents.models import AgentReply
from app.modules.agents.tools import Context, Tool, register
from app.modules.agents.tools.drafting import match
from app.modules.finance import service as finance
from app.modules.hr import service as people
from app.org import service as org

MAX_FIGURES = 12


def signature(ctx: Context) -> str:
    """The person's name, job title and the organisation's name, one a line."""
    user = ctx.db.get(User, ctx.asker.user_id)
    name = user.full_name if user is not None else ctx.asker.full_name
    employee_id = people.employee_of_user(ctx.db, ctx.asker.user_id)
    title = org.position_title(ctx.db, employee_id) if employee_id else None
    found = org.get_organization(ctx.db)
    company = (found.trading_name or found.legal_name) if found else None
    return "\n".join(x for x in (name, title, company) if x)


def _find(choices: list[tuple[uuid.UUID, str]], text: str) -> uuid.UUID | str:
    """The id whose label ("CODE · Name") matches, or why not."""
    options = [(str(i), label) for i, label in choices]
    found = match(options, text) or next(
        (i for i, label in options if label.split(" · ", 1)[-1].lower() == text.lower()), None
    )
    if found:
        return uuid.UUID(found)
    if not text.strip():
        return "Say which one."
    close = [label for _, label in options if text.lower() in label.lower()]
    return f"Several match: {', '.join(close[:5])}." if close else "None matches."


NAMED = {
    "type": "object",
    "properties": {"name": {"type": "string", "description": "The name or code."}},
    "required": ["name"],
    "additionalProperties": False,
}


def _customer_account(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    found = _find(finance.customer_choices(ctx.db), str(args.get("name") or ""))
    if isinstance(found, str):
        return {"error": f"Customer not found. {found}"}
    return {
        "customer": finance.agents.customer_account(ctx.db, ctx.asker, found, today=ctx.today),
        "currency": "NGN",
    }


register(
    Tool(
        name="customer_account",
        description=(
            "One customer's account: contact details, balance, overdue, open invoices (due "
            "dates, what's left) and latest documents, each with a link. For replying to them."
        ),
        parameters=NAMED,
        permission="finance.customer.read",
        kind="business_records",
        area="Customers",
        label=lambda a: f"Looked at {a.get('name', '')}'s account",
        run=_customer_account,
    )
)


def _supplier_account(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    found = _find(finance.supplier_choices(ctx.db), str(args.get("name") or ""))
    if isinstance(found, str):
        return {"error": f"Supplier not found. {found}"}
    return {
        "supplier": finance.agents.supplier_account(ctx.db, ctx.asker, found, today=ctx.today),
        "currency": "NGN",
    }


register(
    Tool(
        name="supplier_account",
        description=(
            "One supplier's account: what's owed to them, overdue, open bills and open "
            "purchase orders, each with a link. For replying to them."
        ),
        parameters=NAMED,
        permission="finance.supplier.read",
        kind="business_records",
        area="Suppliers",
        label=lambda a: f"Looked at {a.get('name', '')}'s account",
        run=_supplier_account,
    )
)


def _figures(raw: Any) -> list[dict[str, str]]:
    out = []
    for f in raw if isinstance(raw, list) else []:
        if not isinstance(f, dict):
            continue
        label, value = str(f.get("label") or "").strip(), str(f.get("value") or "").strip()
        link = str(f.get("link") or "").strip()
        if not (link.startswith("/") and not link.startswith("//")):
            link = ""
        if label and value:
            out.append({"label": label[:80], "value": value[:120], "link": link[:300]})
    return out[:MAX_FIGURES]


def _write_reply(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    if ctx.task_id is None:
        return {"error": "Replies need a task."}
    body = str(args.get("body") or "").strip()
    if not body:
        return {"error": "Write the reply first."}
    position = (
        ctx.db.scalar(
            select(func.max(AgentReply.position)).where(AgentReply.task_id == ctx.task_id)
        )
        or 0
    ) + 1
    figures = _figures(args.get("figures"))
    ctx.db.add(
        AgentReply(
            task_id=ctx.task_id,
            position=position,
            recipient=str(args.get("to") or "").strip()[:200] or "the sender",
            language=str(args.get("language") or "").strip()[:40] or "English",
            body=f"{body[:8000]}\n\n{signature(ctx)}".strip(),
            figures=figures,
            note=str(args.get("note") or "").strip()[:500] or None,
        )
    )
    ctx.db.flush()
    return {
        "written": f"Reply {position}",
        "figures_listed": len(figures),
        "next": "Nothing is sent: the person checks the reply and figures, then copies it.",
    }


register(
    Tool(
        name="write_reply",
        description=(
            "Write a reply to an email or message the person pasted, for them to copy "
            "(nothing is sent). Look at the customer's or supplier's account first if it's "
            "about one. Write in the language of the message. End with the closing line "
            "only (e.g. 'Kind regards,'): the person's name, job title and organisation are "
            "added. Quote only figures a tool showed, and list each in figures."
        ),
        parameters={
            "type": "object",
            "properties": {
                "to": {"type": "string", "description": "Who it's to, e.g. 'Bisi at Ikoyi Dental'"},
                "language": {"type": "string", "description": "The message's language"},
                "body": {"type": "string", "description": "The reply, ending 'Kind regards,'"},
                "figures": {
                    "type": "array",
                    "description": "Every figure quoted, with the link it came from",
                    "items": {
                        "type": "object",
                        "properties": {
                            "label": {"type": "string", "description": "e.g. INV-00231"},
                            "value": {"type": "string", "description": "e.g. ₦118,250.00"},
                            "link": {"type": "string", "description": "From a tool result"},
                        },
                        "required": ["label", "value", "link"],
                        "additionalProperties": False,
                    },
                },
                "note": {
                    "type": "string",
                    "description": "Anything the person must do, e.g. attach an invoice",
                },
            },
            "required": ["to", "language", "body", "figures"],
            "additionalProperties": False,
        },
        permission="agents.task.give",
        kind="directory",
        area="Replies",
        label=lambda a: f"Wrote a reply to {a.get('to', 'the sender')}",
        run=_write_reply,
        reads=False,
        asker_only=True,
    )
)
