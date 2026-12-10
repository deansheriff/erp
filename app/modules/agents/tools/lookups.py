"""Read-only lookups for answering questions (ADR 0041, 18a). Each runs as the person who
gave the task and returns only the fields listed here, with links to the records."""

from decimal import Decimal
from typing import Any

from app.authz.permissions import Scope
from app.modules.agents.tools import Context, Tool, register
from app.modules.expenses import service as expenses
from app.modules.finance import service as finance
from app.modules.hr import service as people
from app.modules.inventory import service as inventory
from app.modules.leave import service as leave
from app.modules.recruitment import service as recruitment

PERSONAL = "personal_details"
QUERY = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Words to search for; empty for all."}
    },
    "required": ["query"],
    "additionalProperties": False,
}
NONE: dict[str, Any] = {"type": "object", "properties": {}, "additionalProperties": False}


def _money(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.2f}"


def _query(args: dict[str, Any]) -> str:
    return str(args.get("query") or "").strip()[:80]


def _me(ctx: Context) -> Any:
    employee = people.employee_of_user(ctx.db, ctx.asker.user_id)
    if employee is None:
        return None
    return employee


# ------------------------------------------------------------------ people


def _find_people(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    found = people.directory_search(ctx.db, ctx.asker, _query(args))
    rows = []
    for e in found[:30]:
        row = {
            "id": str(e.id),  # for drafts; never shown to people
            "name": e.full_name,
            "position": e.position,
            "department": e.department,
            "branch": e.branch,
            "link": f"/directory?q={e.full_name.replace(' ', '+')}",
        }
        if ctx.allows(PERSONAL):
            row["work_email"] = e.work_email
        rows.append(row)
    return {"people": rows, "count": len(rows)}


register(
    Tool(
        name="find_people",
        description=(
            "Search the colleague directory by name, job title or email. Returns names, "
            "positions, departments and branches."
        ),
        parameters=QUERY,
        permission="hr.employee.read",
        kind="directory",
        area="People",
        label=lambda a: (
            f"Searched the directory for “{_query(a)}”" if _query(a) else "Listed the directory"
        ),
        run=_find_people,
    )
)


# ------------------------------------------------------------------ leave and expenses (their own)


def _my_leave(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    employee = _me(ctx)
    if employee is None:
        return {"error": "The person isn't on the HR record, so they have no leave."}
    year = ctx.today.year
    balances = [
        {
            "type": b.type_name,
            "entitlement": _money(b.entitlement),
            "taken": _money(b.taken),
            "pending": _money(b.pending),
            "available": _money(b.available),
        }
        for b in leave.balances_of(ctx.db, employee, year)
        if b.has_balance
    ]
    requests = [
        {
            "type": r.type_name,
            "from": r.start_date.isoformat(),
            "to": r.end_date.isoformat(),
            "days": _money(r.days),
            "status": r.status,
        }
        for r in leave.my_requests(ctx.db, ctx.asker, employee)[:20]
    ]
    return {"year": year, "balances": balances, "requests": requests, "link": "/leave"}


register(
    Tool(
        name="my_leave",
        description=(
            "The person's own leave: this year's balances by type (entitlement, taken, "
            "pending, available) and their recent requests."
        ),
        parameters=NONE,
        permission="leave.request.read",
        kind="hr_records",
        area="Leave",
        label=lambda a: "Looked up your leave balances and requests",
        run=_my_leave,
        reach=Scope.SELF,
    )
)


def _my_claims(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    employee = _me(ctx)
    if employee is None:
        return {"error": "The person isn't on the HR record, so they have no claims."}
    return {
        "claims": [
            {
                "number": d.number,
                "title": d.title,
                "kind": d.kind,
                "total": _money(d.total),
                "status": d.status,
                "submitted": d.submitted_at.date().isoformat() if d.submitted_at else None,
                "link": f"/expenses/{d.id}",
            }
            for d in expenses.mine(ctx.db, ctx.asker, employee)[:30]
        ]
    }


register(
    Tool(
        name="my_expense_claims",
        description="The person's own expense claims and advances, with totals and status.",
        parameters=NONE,
        permission="expenses.claim.create",
        kind="hr_records",
        area="Expenses",
        label=lambda a: "Looked up your expense claims",
        run=_my_claims,
        reach=Scope.SELF,
    )
)


# ------------------------------------------------------------------ customers, suppliers, stock


def _customers(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    rows = finance.customer_rows(ctx.db, ctx.asker, _query(args), ctx.today)
    return {
        "customers": [
            {
                "code": r.code,
                "name": r.name,
                "balance": _money(r.balance),
                "overdue": _money(r.overdue),
                "link": f"/finance/customers/{r.id}",
            }
            for r in rows
        ],
        "currency": "NGN",
    }


register(
    Tool(
        name="find_customers",
        description=(
            "Search customers by name or code. Returns what each owes and how much is overdue."
        ),
        parameters=QUERY,
        permission="finance.customer.read",
        kind="business_records",
        area="Customers",
        label=lambda a: (
            f"Searched customers for “{_query(a)}”" if _query(a) else "Listed customers"
        ),
        run=_customers,
    )
)


def _suppliers(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    rows = finance.supplier_rows(ctx.db, ctx.asker, _query(args), ctx.today)
    return {
        "suppliers": [
            {
                "code": r.code,
                "name": r.name,
                "balance": _money(r.balance),
                "overdue": _money(r.overdue),
                "link": f"/finance/suppliers/{r.id}",
            }
            for r in rows
        ],
        "currency": "NGN",
    }


register(
    Tool(
        name="find_suppliers",
        description=(
            "Search suppliers by name or code. Returns what's owed to each and how much is overdue."
        ),
        parameters=QUERY,
        permission="finance.supplier.read",
        kind="business_records",
        area="Suppliers",
        label=lambda a: (
            f"Searched suppliers for “{_query(a)}”" if _query(a) else "Listed suppliers"
        ),
        run=_suppliers,
    )
)


STOCK = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Item name or code; empty for all."},
        "low_only": {
            "type": "boolean",
            "description": "Only items at or below their reorder level.",
        },
    },
    "required": ["query", "low_only"],
    "additionalProperties": False,
}


def _stock(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    rows = inventory.stock_rows(
        ctx.db, ctx.asker, _query(args), low_only=bool(args.get("low_only"))
    )
    return {
        "items": [
            {
                "code": r.code,
                "name": r.name,
                "category": r.category,
                "on_hand": f"{r.on_hand.normalize():f}",
                "unit": r.unit,
                "reorder_level": f"{r.reorder_level.normalize():f}",
                "low": r.low,
                "link": f"/inventory/items/{r.id}",
            }
            for r in rows
        ]
    }


register(
    Tool(
        name="stock_levels",
        description="Stock on hand by item, with reorder levels; optionally only low items.",
        parameters=STOCK,
        permission="inventory.item.read",
        kind="business_records",
        area="Stock",
        label=lambda a: (
            "Looked up low stock"
            if a.get("low_only")
            else (f"Looked up stock of “{_query(a)}”" if _query(a) else "Looked up stock levels")
        ),
        run=_stock,
    )
)


# ------------------------------------------------------------------ recruitment


def _jobs(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    rows = recruitment.job_rows(ctx.db, ctx.asker)
    return {
        "jobs": [
            {
                "title": r.job.title,
                "status": r.job.status,
                "department": r.department,
                "location": r.location,
                "applications": r.applicants,
                "new": r.new_applicants,
                "hired": r.filled,
                "link": f"/hr/recruitment/jobs/{r.job.id}",
            }
            for r in rows[:50]
        ]
    }


register(
    Tool(
        name="open_jobs",
        description="Published jobs with their applications, new applications and hires.",
        parameters=NONE,
        permission="recruitment.job.manage",
        kind="business_records",
        area="Recruitment",
        label=lambda a: "Looked up open jobs",
        run=_jobs,
    )
)
