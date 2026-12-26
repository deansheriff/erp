"""The checks on the forecasts (ADR 0043, 20b): stock about to run out, cash running low,
customers paying late or over their limit, and projects heading over budget or late. They
look at how things stand now, so a warning closes itself once that changes."""

import uuid
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.formatting import format_money
from app.modules.checks import common
from app.modules.checks.found import Found, Record, day, people, signature
from app.modules.forecasts import service as forecasts

ONE_PAGE = uuid.UUID(int=0)  # a page of its own, not one record


def _plain(quantity: Decimal) -> str:
    return f"{quantity.normalize():,f}"


def _days(count: int) -> str:
    return f"{count} day{'s' if count != 1 else ''}"


def stock(db: Session, now: datetime) -> list[Found]:
    out = []
    for r in forecasts.stock.rows(db):
        if r.days_left is None or r.runs_out is None:
            reason = f"{_plain(r.on_hand)} left, at or below its reorder level."
        elif r.days_left == 0:
            reason = f"It has run out or runs out today. Delivery takes {_days(r.delivery)}."
        else:
            reason = (
                f"Runs out in {_days(r.days_left)}, on {day(r.runs_out)}. "
                f"Delivery takes {_days(r.delivery)}."
            )
        facts = [
            ("In stock", f"{_plain(r.on_hand)} {r.unit}"),
            ("On order", f"{_plain(r.on_order)} {r.unit}"),
            ("Used a day", _plain(r.use.quantize(Decimal("0.1"))) if r.use else "Not known yet"),
            (
                "Delivery takes",
                f"{_days(r.delivery)}{'' if r.delivery_known else ', the figure in settings'}",
            ),
        ]
        if r.from_warehouse:
            facts.append(("Restocked by transfer from", r.from_warehouse))
        out.append(
            Found(
                common.STOCK,
                f"stock:{r.item_id}:{r.warehouse_id}",
                # Marked fine, it returns when it's restocked and runs low again, or turns High.
                signature(r.restocked_on, r.high),
                f"{r.name}, {r.warehouse}",
                reason,
                now,
                [
                    Record("reorder", ONE_PAGE, "Reorder page"),
                    Record("item", r.item_id, f"{r.code}: {r.name}"),
                ],
                high=r.high,
                facts=tuple(facts),
                brief=(f"Item: {r.name}, in {r.warehouse}.", *(f"{k}: {v}." for k, v in facts)),
            )
        )
    return out


def cash(db: Session, now: datetime) -> list[Found]:
    f = forecasts.cash.forecast(db)
    week = f.low
    if week is None:
        return []
    below = "zero" if week.closing < 0 or f.floor is None else format_money(f.floor)
    after = f" after {week.biggest_out.split(',')[0].lower()}" if week.biggest_out else ""
    facts = (
        ("Cash today", format_money(f.today)),
        ("Lowest point", f"{format_money(f.lowest.closing)}, week of {day(f.lowest.start)}"),
        ("Lowest to keep", format_money(f.floor) if f.floor is not None else "Not set"),
    )
    return [
        Found(
            common.CASH,
            "cash",
            signature(week.start, f.negative),
            "Cash forecast",
            f"Falls below {below} in the week of {day(week.start)}. It reaches "
            f"{format_money(week.closing)}{after}.",
            now,
            [Record("cash", ONE_PAGE, "Cash forecast")],
            amount=week.closing,
            high=f.negative,
            facts=facts,
            brief=(
                *(f"{k}: {v}." for k, v in facts),
                f"Paid out in the week of {day(week.start)}: "
                + "; ".join(f"{k} {format_money(v)}" for k, v in week.money_out.items())
                + ".",
            ),
        )
    ]


def paying_late(db: Session, now: datetime) -> list[Found]:
    out = []
    for late in forecasts.customers.later_than_usual(db):
        i, usual = late.invoice, late.usual
        whose = "They usually pay" if usual.own else "Customers usually pay"
        pays = "on time" if not usual.days else f"{_days(usual.days)} late"
        out.append(
            Found(
                common.LATE,
                f"late:{i.id}",
                signature(i.id),
                f"{i.number}, {late.customer}",
                f"{_days(i.days_late)} late. {whose} {pays}.",
                now,
                [
                    Record("invoice", i.id, f"{i.number}, {format_money(i.balance)} left"),
                    Record("customer", late.customer_id, f"{late.customer}, customer"),
                ],
                amount=i.balance,
                facts=(
                    ("Due", day(i.due)),
                    ("Left to pay", format_money(i.balance)),
                    ("Usually pays", f"{usual.label}, {usual.basis}"),
                ),
                brief=(
                    f"Invoice {i.number} was due on {day(i.due)} and has "
                    f"{format_money(i.balance)} left to pay. It's {_days(i.days_late)} late.",
                    f"{whose} {pays}.",
                ),
            )
        )
    return out


def over_limit(db: Session, now: datetime) -> list[Found]:
    out = []
    for c in forecasts.customers.over_limit(db):
        records = [Record("customer", c.customer_id, f"{c.customer}, customer")]
        if c.invoice_id:
            records.insert(0, Record("invoice", c.invoice_id, f"{c.invoice}, their newest invoice"))
        owes, limit = format_money(c.balance), format_money(c.limit)
        out.append(
            Found(
                common.LIMIT,
                f"limit:{c.customer_id}",
                signature(str(c.limit), c.invoice_id),
                c.customer,
                f"They owe {owes}. Their limit is {limit}.",
                now,
                records,
                amount=c.balance,
                facts=(
                    ("Owes now", owes),
                    ("Limit", limit),
                    ("Over by", format_money(c.balance - c.limit)),
                ),
                brief=(
                    f"A customer owes {owes} and has a credit limit of {limit}.",
                    *((f"Their newest invoice is {c.invoice}.",) if c.invoice else ()),
                ),
                involved=people(*c.people),
            )
        )
    return out


def over_budget(db: Session, now: datetime) -> list[Found]:
    out = []
    for p in forecasts.projects.outlooks(db):
        if not p.warns_cost or p.final_cost is None or p.over is None:
            continue
        facts = (
            ("Budget", format_money(p.budget)),
            ("Spent so far", format_money(p.cost)),
            ("Heading for", format_money(p.final_cost)),
            _progress(p),
        )
        out.append(
            Found(
                common.OVER,
                f"over:{p.id}",
                # Marked fine, it returns for a new budget or another 25% over.
                signature(str(p.budget), p.over_percent // 25),
                f"{p.code} {p.name}",
                f"Heading for {format_money(p.final_cost)}, {p.over_percent}% over its "
                f"{format_money(p.budget)} budget.",
                now,
                [Record("project", p.id, f"{p.code}: {p.name}")],
                amount=p.over,
                facts=facts,
                brief=(f"Project: {p.name}.", *(f"{k}: {v}." for k, v in facts)),
                owner=p.manager_user_id,
            )
        )
    return out


def _progress(p: forecasts.projects.Outlook) -> tuple[str, str]:
    if p.tasks:
        return "Tasks done", f"{p.done} of {p.tasks}"
    return "Time passed", f"{p.percent}%"


def finishing_late(db: Session, now: datetime) -> list[Found]:
    out = []
    for p in forecasts.projects.outlooks(db):
        if not p.warns_finish:
            continue
        paced = p.days_late >= p.finish_by and p.finish is not None and p.end is not None
        parts, facts = [], [_progress(p)]
        if p.end:
            facts.append(("End date", day(p.end)))
        if paced and p.finish:
            parts.append(f"Heading to finish on {day(p.finish)}, {_days(p.days_late)} late.")
            facts.append(("Heading to finish", day(p.finish)))
        if p.overdue:
            _, name, due = p.overdue[0]
            more = len(p.overdue) - 1
            also = f" So {'are' if more > 1 else 'is'} {more} more." if more else ""
            parts.append(f'The milestone "{name}" was due on {day(due)} and isn\'t done.{also}')
            facts.extend((f"Milestone, {n}", f"was due {day(d)}") for _, n, d in p.overdue[:5])
        out.append(
            Found(
                common.FINISH,
                f"finish:{p.id}",
                # Marked fine, it returns for a new end date, another milestone or 4 more weeks.
                signature(
                    p.end, [str(m) for m, _, _ in p.overdue], p.days_late // 28 if paced else None
                ),
                f"{p.code} {p.name}",
                " ".join(parts),
                now,
                [Record("project", p.id, f"{p.code}: {p.name}")],
                facts=tuple(facts),
                brief=(f"Project: {p.name}.", *(f"{k}: {v}." for k, v in facts)),
                owner=p.manager_user_id,
            )
        )
    return out


RULES: dict[str, Callable[[Session, datetime], list[Found]]] = {
    common.STOCK: stock,
    common.CASH: cash,
    common.LATE: paying_late,
    common.LIMIT: over_limit,
    common.OVER: over_budget,
    common.FINISH: finishing_late,
}


def look(db: Session, on: set[str], *, now: datetime, full: bool) -> list[Found]:
    """All of them on a full run. A quick one only looks at credit limits, so an invoice
    just issued over one is noticed at once."""
    wanted = [c for c in RULES if c in on and (full or c == common.LIMIT)]
    return [found for check in wanted for found in RULES[check](db, now)]
